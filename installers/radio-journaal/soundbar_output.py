"""Google Cast v2 playback and a short-lived, single-file MP3 server for De soundbar."""
from __future__ import annotations

import contextlib
import http.server
import json
import queue
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.request
from pathlib import Path

DEVICE_NAME = "De soundbar"
DEVICE_MAC = "E037BF217934"
DEVICE_UDN = "8457a6d1-1964-6e6b-3d38-bff44b15611c"
HOSTS = ("8457a6d1-1964-6e6b-3d38-bff44b15611c.local", "192.168.1.185")
INFO_PORT = 8008
PORT = 8009
STREAM_PORT = 8765
TIMEOUT = 5

NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
NS_MEDIA = "urn:x-cast:com.google.cast.media"
DEFAULT_MEDIA_RECEIVER = "CC1AD845"


class SoundbarError(Exception):
    pass


def resolve_host(host: str) -> str:
    # libc's mDNS timeout can greatly exceed a socket timeout.
    try:
        socket.inet_aton(host)
        return host
    except OSError:
        pass
    result: queue.Queue[str | None] = queue.Queue()

    def resolve():
        try:
            result.put(socket.gethostbyname(host))
        except OSError:
            result.put(None)

    threading.Thread(target=resolve, daemon=True).start()
    try:
        address = result.get(timeout=2)
    except queue.Empty:
        address = None
    if not address:
        raise SoundbarError(f"Cannot resolve {host}.")
    return address


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _decode_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise SoundbarError("Ongeldig Cast-bericht van De soundbar.")
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def _encode_cast_message(source_id: str, dest_id: str, namespace: str, payload: dict) -> bytes:
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    def field_varint(num: int, val: int) -> bytes:
        return _encode_varint((num << 3) | 0) + _encode_varint(val)

    def field_bytes(num: int, raw: bytes) -> bytes:
        return _encode_varint((num << 3) | 2) + _encode_varint(len(raw)) + raw

    body = (
        field_varint(1, 0)  # CASTV2_1_0
        + field_bytes(2, source_id.encode("utf-8"))
        + field_bytes(3, dest_id.encode("utf-8"))
        + field_bytes(4, namespace.encode("utf-8"))
        + field_varint(5, 0)  # STRING
        + field_bytes(6, payload_bytes)
    )
    return struct.pack(">I", len(body)) + body


def _decode_cast_message(data: bytes) -> dict:
    pos = 0
    end = len(data)
    fields: dict[int, object] = {}
    while pos < end:
        tag, pos = _decode_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _decode_varint(data, pos)
            fields[field_num] = val
        elif wire_type == 2:
            length, pos = _decode_varint(data, pos)
            val = data[pos : pos + length]
            pos += length
            fields[field_num] = val
        elif wire_type == 5:
            pos += 4
        elif wire_type == 1:
            pos += 8
        else:
            raise SoundbarError("Onbekend Cast-veldtype ontvangen.")
    raw = fields.get(6, b"")
    try:
        payload = json.loads(raw.decode("utf-8")) if isinstance(raw, bytes) and raw else {}
    except (ValueError, UnicodeDecodeError):
        payload = {}
    return {
        "source_id": fields.get(2, b"").decode("utf-8", errors="replace") if isinstance(fields.get(2), bytes) else "",
        "destination_id": fields.get(3, b"").decode("utf-8", errors="replace") if isinstance(fields.get(3), bytes) else "",
        "namespace": fields.get(4, b"").decode("utf-8", errors="replace") if isinstance(fields.get(4), bytes) else "",
        "payload": payload,
    }


class Client:
    def __init__(self, hosts=HOSTS, port: int = PORT, info_port: int = INFO_PORT):
        self.hosts = hosts
        self.port = port
        self.info_port = info_port
        self.host = ""
        self.source_id = "sender-0"
        self._req_id = 0
        self._sock: ssl.SSLSocket | None = None
        self._connected_transports: set[str] = set()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _verify_identity(self, address: str) -> bool:
        try:
            url = f"http://{address}:{self.info_port}/setup/eureka_info"
            with self.opener.open(url, timeout=2) as response:
                info = json.loads(response.read(64 * 1024))
        except (OSError, ValueError):
            return False
        mac = re.sub(r"[^0-9A-F]", "", str(info.get("mac_address", "")).upper())
        udn = str(info.get("ssdp_udn", "")).lower()
        return mac == DEVICE_MAC or udn == DEVICE_UDN

    def connect(self) -> "Client":
        for host in self.hosts:
            try:
                address = resolve_host(host)
                if not self._verify_identity(address):
                    continue
                raw = socket.create_connection((address, self.port), timeout=TIMEOUT)
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                self._sock = ctx.wrap_socket(raw, server_hostname=address)
                self._sock.settimeout(TIMEOUT)
                self.host = address
                self._connected_transports.clear()
                self.send("receiver-0", NS_CONNECTION, {"type": "CONNECT"})
                return self
            except (OSError, SoundbarError):
                self.close()
                continue
        raise SoundbarError(
            "De soundbar is offline of niet herkend. Controleer de stroom en netwerkverbinding."
        )

    def close(self):
        if self._sock:
            with contextlib.suppress(OSError):
                self._sock.close()
            self._sock = None
        self._connected_transports.clear()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *_):
        self.close()

    def next_req_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def send(self, dest_id: str, namespace: str, payload: dict):
        if not self._sock:
            raise SoundbarError("Geen actieve verbinding met De soundbar.")
        try:
            self._sock.sendall(_encode_cast_message(self.source_id, dest_id, namespace, payload))
        except OSError as exc:
            raise SoundbarError(
                "De soundbar reageert niet. Controleer de stroom en netwerkverbinding."
            ) from exc

    def ensure_transport(self, transport_id: str):
        if transport_id not in self._connected_transports:
            self.send(transport_id, NS_CONNECTION, {"type": "CONNECT"})
            self._connected_transports.add(transport_id)

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise SoundbarError("De soundbar heeft de verbinding verbroken.")
            buf.extend(chunk)
        return bytes(buf)

    def recv(self, timeout: float | None = None) -> dict | None:
        if not self._sock:
            raise SoundbarError("Geen actieve verbinding met De soundbar.")
        prev = self._sock.gettimeout()
        if timeout is not None:
            self._sock.settimeout(timeout)
        try:
            header = self._recv_exact(4)
            (length,) = struct.unpack(">I", header)
            if length <= 0 or length > 1024 * 1024:
                raise SoundbarError("Ongeldige berichtgrootte van De soundbar.")
            body = self._recv_exact(length)
        except socket.timeout:
            return None
        except OSError as exc:
            raise SoundbarError(
                "De soundbar reageert niet. Controleer de stroom en netwerkverbinding."
            ) from exc
        finally:
            if timeout is not None and self._sock:
                with contextlib.suppress(OSError):
                    self._sock.settimeout(prev)
        msg = _decode_cast_message(body)
        if msg["namespace"] == NS_HEARTBEAT and msg["payload"].get("type") == "PING":
            self.send(msg["source_id"], NS_HEARTBEAT, {"type": "PONG"})
        return msg

    def wait_for(self, predicate, timeout: float = 15.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SoundbarError(
                    "De soundbar reageert niet op tijd. Controleer de stroom en netwerkverbinding."
                )
            msg = self.recv(timeout=min(remaining, 1.0))
            if msg is not None and predicate(msg):
                return msg

    def receiver_status(self, timeout: float = 8.0) -> dict:
        req_id = self.next_req_id()
        self.send("receiver-0", NS_RECEIVER, {"type": "GET_STATUS", "requestId": req_id})
        msg = self.wait_for(
            lambda m: m["namespace"] == NS_RECEIVER
            and m["payload"].get("type") == "RECEIVER_STATUS"
            and m["payload"].get("requestId") == req_id,
            timeout=timeout,
        )
        return msg["payload"].get("status", {})

    def unmute_if_muted(self, status: dict | None = None):
        st = status if status is not None else self.receiver_status()
        if st.get("volume", {}).get("muted") is True:
            req_id = self.next_req_id()
            self.send(
                "receiver-0",
                NS_RECEIVER,
                {"type": "SET_VOLUME", "volume": {"muted": False}, "requestId": req_id},
            )

    def launch_media_receiver(self) -> tuple[str, str]:
        status = self.receiver_status()
        self.unmute_if_muted(status)
        for app in status.get("applications", []):
            if app.get("appId") == DEFAULT_MEDIA_RECEIVER and app.get("transportId") and app.get("sessionId"):
                return app["sessionId"], app["transportId"]
        req_id = self.next_req_id()
        self.send(
            "receiver-0",
            NS_RECEIVER,
            {"type": "LAUNCH", "appId": DEFAULT_MEDIA_RECEIVER, "requestId": req_id},
        )
        msg = self.wait_for(
            lambda m: m["namespace"] == NS_RECEIVER
            and (
                m["payload"].get("type") == "LAUNCH_ERROR"
                or (
                    m["payload"].get("type") == "RECEIVER_STATUS"
                    and any(
                        a.get("appId") == DEFAULT_MEDIA_RECEIVER and a.get("transportId")
                        for a in m["payload"].get("status", {}).get("applications", [])
                    )
                )
            ),
            timeout=20.0,
        )
        if msg["payload"].get("type") == "LAUNCH_ERROR":
            raise SoundbarError("De soundbar kon de mediaspeler niet starten.")
        for app in msg["payload"].get("status", {}).get("applications", []):
            if app.get("appId") == DEFAULT_MEDIA_RECEIVER and app.get("transportId") and app.get("sessionId"):
                return app["sessionId"], app["transportId"]
        raise SoundbarError("De soundbar gaf geen actieve mediasessie terug.")

    def load(self, transport_id: str, url: str, title: str) -> int:
        self.ensure_transport(transport_id)
        req_id = self.next_req_id()
        self.send(
            transport_id,
            NS_MEDIA,
            {
                "type": "LOAD",
                "requestId": req_id,
                "autoplay": True,
                "currentTime": 0,
                "media": {
                    "contentId": url,
                    "streamType": "BUFFERED",
                    "contentType": "audio/mpeg",
                    "metadata": {
                        "metadataType": 3,
                        "title": title,
                        "artist": "Radio Journaal",
                    },
                },
            },
        )
        return req_id

    def request_media_status(self, transport_id: str) -> int:
        self.ensure_transport(transport_id)
        req_id = self.next_req_id()
        self.send(transport_id, NS_MEDIA, {"type": "GET_STATUS", "requestId": req_id})
        return req_id

    def stop_owned(self, url: str, session_id: str = ""):
        # Another app or Cast sender may have taken over since this bulletin began.
        status = self.receiver_status(timeout=5.0)
        app = next(
            (a for a in status.get("applications", []) if a.get("appId") == DEFAULT_MEDIA_RECEIVER),
            None,
        )
        if not app:
            return
        if session_id and app.get("sessionId") != session_id:
            return
        transport_id = app.get("transportId")
        if not transport_id:
            return
        req_id = self.request_media_status(transport_id)
        try:
            msg = self.wait_for(
                lambda m: m["namespace"] == NS_MEDIA
                and m["payload"].get("type") == "MEDIA_STATUS"
                and m["payload"].get("requestId") == req_id,
                timeout=4.0,
            )
            statuses = msg["payload"].get("status", [])
        except SoundbarError:
            statuses = []
        current_url = ""
        if statuses:
            current_url = (statuses[0].get("media") or {}).get("contentId") or ""
            if current_url and current_url != url:
                return
            media_session_id = statuses[0].get("mediaSessionId")
            if media_session_id is not None and statuses[0].get("playerState") != "IDLE":
                self.send(
                    transport_id,
                    NS_MEDIA,
                    {"type": "STOP", "mediaSessionId": media_session_id, "requestId": self.next_req_id()},
                )
        if app.get("sessionId") and (
            current_url == url
            or not statuses
            or (not current_url and statuses[0].get("playerState") == "IDLE")
        ):
            self.send(
                "receiver-0",
                NS_RECEIVER,
                {"type": "STOP", "sessionId": app["sessionId"], "requestId": self.next_req_id()},
            )

    def local_address(self) -> str:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((self.host, self.port))
            return route.getsockname()[0]


def stop_session(session: dict):
    if session.get("host") and session.get("url"):
        with Client(hosts=(session["host"],)).connect() as client:
            client.stop_owned(session["url"], session.get("session_id", ""))


class AudioServer:
    """Expose exactly one recording to exactly the verified soundbar, with ranges."""

    def __init__(self, audio: Path, local_address: str, peer: str, port: int = STREAM_PORT):
        payload = audio.read_bytes()
        path = "/" + secrets.token_urlsafe(24) + "/bulletin.mp3"

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.serve(head=True)

            def do_GET(self):
                self.serve(head=False)

            def serve(self, head: bool):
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
                        self.wfile.write(payload[start : end + 1])

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True

            def get_request(self):
                connection, address = super().get_request()
                connection.settimeout(5)
                return connection, address

        self.server = Server((local_address, port), Handler)
        self.url = f"http://{local_address}:{self.server.server_port}{path}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )

    def __enter__(self) -> "AudioServer":
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
