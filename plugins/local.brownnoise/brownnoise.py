#!/usr/bin/env python3
"""BrownNoise.com audio relay and identity-checked living-room BluOS controls."""

import argparse
from contextlib import contextmanager
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
import xml.etree.ElementTree as ET


CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "omarchy/brownnoise.json"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "omarchy/brownnoise"
PLUGIN_VERSION = "1.1.0"  # Keep in step with manifest.json; install.py guards both.
SOURCE_URL = "https://brownnoise.com/sites/brownnoise/brown_noise_loop.m4a?v=a0bc663"
SERVICE = "omarchy-brownnoise.service"
TIMEOUT = 4
ACTIVE_STATES = ("play", "stream", "connecting")
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOG = logging.getLogger("brownnoise")
POLL_INTERVAL = 30
RECOVERY_GRACE = 30
MAX_RETRY_DELAY = 60
RESOLVE_TIMEOUT = TIMEOUT

_boot_id = None


def boot_id():
    """Kernel boot id, read lazily so importing this module can never fail.

    Without one, fall back to a per-process value: playback intents written
    by any other process (or an earlier run) then never match, which fails
    safe - a session is forgotten rather than music starting by itself.
    """
    global _boot_id
    if _boot_id is None:
        try:
            _boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip() or str(time.monotonic_ns())
        except OSError:
            _boot_id = str(time.monotonic_ns())
    return _boot_id


def idle_snapshot(**extra):
    return dict(ok=False, playing=False, ours=False, state="stop", other_audio=False,
                grouped=False, muted=False, **extra)


def read_intent():
    """A playback session survives service restarts, but never a machine reboot."""
    try:
        intent = json.loads((CACHE / "playback.json").read_text())
        if (intent["boot"] == boot_id() and type(intent["enabled"]) is bool
                and type(intent["interrupted"]) is bool
                and type(intent["pending_pause"]) is bool
                and isinstance(intent["session"], str)
                and type(intent["started"]) in (float, int)):
            return intent
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return dict(boot=boot_id(), enabled=False, interrupted=False, pending_pause=False,
                session="", started=0)


def save_intent(intent):
    # Callers hold control.lock. Atomic replacement also makes unlocked UI reads safe.
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=CACHE, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(intent, output)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(CACHE / "playback.json")
    finally:
        temporary.unlink(missing_ok=True)
    # fsync the rename itself, so a power cut cannot resurrect the old intent.
    directory = os.open(CACHE, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def set_intent(enabled, *, pending_pause=False):
    intent = dict(boot=boot_id(), enabled=enabled, interrupted=False,
                  pending_pause=pending_pause, session=str(time.monotonic_ns()),
                  started=time.monotonic())
    save_intent(intent)
    return intent


class StreamActivity:
    """Track actual writes, separately from BluOS's sometimes stale 'stream' state."""

    def __init__(self):
        self.mutex = threading.Lock()
        self.connections = {}
        self.failures = {}

    def progress(self, connection, address):
        with self.mutex:
            self.connections[connection] = (address, time.monotonic())

    def closed(self, connection, address, failure=False):
        with self.mutex:
            self.connections.pop(connection, None)
            if failure:
                self.failures[address] = time.monotonic()

    def healthy(self, address):
        with self.mutex:
            return any(peer == address and time.monotonic() - when < 15
                       for peer, when in self.connections.values())

    def failed_since(self, address, since):
        with self.mutex:
            return self.failures.get(address, 0) > since


class NoiseError(Exception):
    pass


def load_config(path=CONFIG):
    try:
        config = json.loads(path.read_text())
        if not isinstance(config, dict):
            raise ValueError()
        host = config["host"]
        if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9.-]+", host):
            raise ValueError()
        if not re.fullmatch(r"[0-9A-Fa-f]{12}", config["device_mac"]):
            raise ValueError()
        if not re.fullmatch(r"[0-9a-f]{48}", config["token"]):
            raise ValueError()
        if type(config["port"]) is not int or not 1024 <= config["port"] <= 65535:
            raise ValueError()
        return config
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NoiseError(f"Configuratie ontbreekt of is ongeldig: {path}. Voer install.py uit.") from error


def stream_path(config):
    return f"/brownnoise/{config['token']}/stream.mp3"


def owns_stream(url, config):
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.scheme == "http" and parsed.port == config["port"]
                and parsed.path == stream_path(config) and not parsed.query and not parsed.fragment)
    except ValueError:
        return False


@contextmanager
def lock(name):
    CACHE.mkdir(parents=True, exist_ok=True)
    with (CACHE / name).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def prepare_audio():
    """Decode once: looping PCM avoids reintroducing AAC priming at each seam."""
    with lock("prepare.lock"):
        target = CACHE / "loop.wav"
        if target.exists():
            try:
                with wave.open(str(target), "rb") as audio:
                    if audio.getnframes() > 0 and audio.getframerate() == 44100 and audio.getnchannels() == 2:
                        return target
            except (OSError, EOFError, wave.Error):
                pass
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            source = Path(folder) / "source.m4a"
            try:
                request = urllib.request.Request(SOURCE_URL, headers={
                    "User-Agent": f"Omarchy-BrownNoise/{PLUGIN_VERSION}", "Accept": "audio/mp4,*/*;q=0.8",
                })
                # TLS authenticates brownnoise.com; the size cap and the PCM
                # sanity check below are the integrity checks on top of it.
                with urllib.request.urlopen(request, timeout=20) as response:
                    data = response.read(10 * 1024 * 1024 + 1)
                if not data or len(data) > 10 * 1024 * 1024:
                    raise NoiseError("De audio van brownnoise.com heeft een onverwachte grootte.")
                source.write_bytes(data)
                decoded = Path(folder) / "loop.wav"
                subprocess.run([
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(source), "-map", "0:a:0", "-t", "120", "-ar", "44100",
                    "-ac", "2", "-c:a", "pcm_s16le", str(decoded),
                ], check=True, capture_output=True, timeout=30)
                with wave.open(str(decoded), "rb") as audio:
                    if audio.getnframes() < 44100:
                        raise NoiseError("De audio van brownnoise.com is te kort.")
                decoded.replace(target)  # Only the decoded loop is ever read back.
            except (OSError, urllib.error.URLError, subprocess.SubprocessError, wave.Error) as error:
                raise NoiseError("De opname kon niet worden geladen. Controleer internet en ffmpeg.") from error
        return target


RESOLVER_PROGRAM = (
    "import socket, sys\n"
    "print(socket.getaddrinfo(sys.argv[1], None, socket.AF_INET)[0][4][0])\n")


def resolve_host(host, timeout=RESOLVE_TIMEOUT):
    """Resolve one host with a hard deadline; gethostbyname itself cannot time out."""
    try:
        # A valid numeric address needs no lookup, and a malformed one is not a
        # name worth resolving (this service only ever connects over IPv4).
        return socket.inet_ntop(socket.AF_INET, socket.inet_pton(socket.AF_INET, host))
    except OSError:
        pass
    # A Python thread cannot be killed and NSS/mDNS lookups release the GIL
    # while they wait, so polling one non-daemon worker per attempt would
    # spawn an unbounded thread exactly when the resolver is wedged. Resolve
    # in a short-lived helper process instead: subprocesses can be reaped.
    try:
        completed = subprocess.run(
            [sys.executable, "-c", RESOLVER_PROGRAM, host],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError(f"Naamomzetting voor {host} duurde langer dan {timeout:g}s") from error
    except OSError as error:
        raise socket.gaierror(socket.EAI_AGAIN, "Naamomzetting tijdelijk mislukt") from error
    address = completed.stdout.strip()
    if completed.returncode == 0:
        try:
            return socket.inet_ntop(socket.AF_INET,
                                    socket.inet_pton(socket.AF_INET, address))
        except OSError:
            pass
    raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")


class Player:
    def __init__(self, config):
        self.config = config
        self.base = ""
        self.address = ""
        self.identity = None

    def request(self, path):
        try:
            with LOCAL_HTTP.open(self.base + path, timeout=TIMEOUT) as response:
                result = ET.fromstring(response.read(1024 * 1024))
        except (OSError, ValueError, urllib.error.URLError, ET.ParseError) as error:
            raise NoiseError("De Roksan reageert niet. Controleer de voeding en netwerkverbinding.") from error
        if result.tag.lower() == "error":
            raise NoiseError(result.findtext("message") or "De Roksan heeft de opdracht geweigerd.")
        return result

    def connect(self):
        # Exactly one configured host: resolve it once and pin every later
        # command to the address whose identity we verified.
        # Bounded: callers may hold control.lock (recovery, CLI commands).
        try:
            address = resolve_host(self.config["host"])
            self.base = f"http://{address}:11000"
            identity = self.request("/SyncStatus")
        except (OSError, NoiseError) as error:
            raise NoiseError("Roksan · Woonkamer is offline of niet herkend. "
                             "Controleer de netwerkverbinding.") from error
        mac = re.sub(r"[^0-9A-F]", "", identity.get("mac", "").upper())
        if identity.tag != "SyncStatus" or mac != self.config["device_mac"].upper():
            raise NoiseError("Roksan · Woonkamer is offline of niet herkend. "
                             "Controleer de netwerkverbinding.")
        self.address = address
        self.identity = identity
        return self

    def snapshot(self):
        root = self.request("/Status")
        if root.tag != "status":
            raise NoiseError("De Roksan gaf een ongeldige afspeelstatus terug.")
        url = root.findtext("streamUrl", "")
        own = owns_stream(url, self.config)
        state = root.findtext("state", "stop")
        return {
            "ok": True, "device": self.identity.get("name", "Roksan · Woonkamer"),
            "state": state, "ours": own, "playing": own and state in ("play", "stream"),
            "muted": root.findtext("mute") == "1", "seconds": root.findtext("secs", "0"),
            "other_audio": not own and state in ACTIVE_STATES,
            "other_source": not own and bool(url or root.findtext("service")
                                              or root.findtext("inputId") or root.findtext("title1")),
            "grouped": bool(self.identity.findall("slave")) or self.identity.find("master") is not None,
        }

    def local_stream_url(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((self.address, 11000))
            address = route.getsockname()[0]
        return f"http://{address}:{self.config['port']}{stream_path(self.config)}"

    def start_stream(self):
        # Always resolve the current route again, including after DHCP/interface changes.
        self.request("/Play?" + urllib.parse.urlencode({
            "url": self.local_stream_url(), "title": "Brown Noise · brownnoise.com",
        }))

    def control(self, action):
        before = self.snapshot()
        if action == "toggle":
            action = "pause" if before["ours"] and before["state"] in ACTIVE_STATES else "play"
        if action == "pause":
            set_intent(False, pending_pause=True)
            # A stale UI click must never pause radio or another controller's source.
            if before["ours"] and before["state"] in ACTIVE_STATES:
                self.request("/Pause")
            set_intent(False)
        elif action == "play":
            if before["grouped"]:
                raise NoiseError("De Roksan is gegroepeerd. Maak hem eerst los in BluOS om alleen de woonkamer te bedienen.")
            ensure_service(self.config)
            set_intent(True)
            if before["ours"] and before["state"] in ACTIVE_STATES:
                return self.snapshot()
            # A fresh URL also recovers a stopped stream or a changed computer IP.
            self.start_stream()
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                result = self.snapshot()
                if result["playing"]:
                    return result
                time.sleep(0.4)
            raise NoiseError("De Roksan start de stream niet. Controleer of deze computer op hetzelfde netwerk staat (TCP-poort "
                             + str(self.config["port"]) + ").")
        else:
            raise NoiseError("Onbekende afspeelopdracht.")
        return self.snapshot()


class Recovery:
    """Serialized, intent-aware recovery; never owns the player's volume or queue."""

    def __init__(self, config, activity, player_factory=Player):
        self.config = config
        self.activity = activity
        self.player_factory = player_factory
        self.next_check = 0
        self.session = None
        self.missing_since = None
        self.retry_delay = POLL_INTERVAL
        self.status = idle_snapshot(error="Verbinden met de woonkamer…")
        self.status_session = None
        # Do not take control.lock before the HTTP health endpoint is listening:
        # a Play command may hold it while waiting for ensure_service().
        intent = read_intent()
        self.startup_session = intent["session"] if intent["enabled"] else None

    def interrupted(self, intent, reason):
        if not intent["interrupted"]:
            intent["interrupted"] = True
            save_intent(intent)
            LOG.warning("Herstel nodig: %s", reason)

    def publish(self, status, intent, recovering=False):
        self.status_session = intent["session"]
        self.status = dict(status, recovery_enabled=intent["enabled"],
                           recovering=recovering, pending_pause=intent["pending_pause"])

    def cancel(self, intent, reason):
        if intent["enabled"] or intent["pending_pause"]:
            intent = set_intent(False)
            LOG.info("Automatisch herstel uitgeschakeld: %s", reason)
        self.missing_since = None
        return intent

    def step(self):
        intent = read_intent()
        now = time.monotonic()
        if intent["session"] != self.session:
            self.session = intent["session"]
            self.next_check = 0
            self.missing_since = None
            self.retry_delay = POLL_INTERVAL
        if now < self.next_check:
            return
        # The CLI takes this same lock. A queued Pause cancels retries, even offline.
        with lock("control.lock"):
            intent = read_intent()
            if self.startup_session == intent["session"] and intent["enabled"]:
                # Audio sockets cannot survive a service restart.
                self.interrupted(intent, "streamdienst opnieuw gestart")
            self.startup_session = None
            self.next_check = time.monotonic() + POLL_INTERVAL
            try:
                player = self.player_factory(self.config).connect()
                status = player.snapshot()
                if not status.get("ours") and status.get("state") not in (
                        "play", "stream", "connecting", "pause", "stop"):
                    # A state this build does not know, on a source that is not
                    # ours: the player may be starting something else. Never
                    # hijack it on a guess; recovery only owns its own stream.
                    intent = self.cancel(intent, "onbekende afspeelstatus")
                elif status["grouped"] or status.get("other_source") or status.get("other_audio"):
                    intent = self.cancel(intent, "andere bron of gegroepeerde speler")
                elif intent["pending_pause"]:
                    if status["ours"] and status["state"] in ACTIVE_STATES:
                        player.request("/Pause")
                        status = player.snapshot()
                    intent = self.cancel(intent, "pauze bevestigd")
                elif intent["enabled"]:
                    if status["state"] == "pause":
                        intent = self.cancel(intent, "speler gepauzeerd")
                    else:
                        if self.activity.failed_since(player.address, intent["started"]):
                            self.interrupted(intent, "audio-timeout of encoderfout")
                        if status["playing"] and self.activity.healthy(player.address):
                            if intent["interrupted"]:
                                LOG.info("Brown Noise hersteld; speler ontvangt weer audio")
                                intent["interrupted"] = False
                                # Consume old relay failure events after successful recovery.
                                intent["started"] = time.monotonic()
                                save_intent(intent)
                            self.missing_since = None
                            self.retry_delay = POLL_INTERVAL
                        elif status["state"] == "stop" and not intent["interrupted"]:
                            intent = self.cancel(intent, "speler gestopt zonder verbindingsfout")
                        elif status["state"] not in (*ACTIVE_STATES, "stop") and not status["ours"]:
                            intent = self.cancel(intent, "onbekende afspeelstatus")
                        else:
                            # Our stream in an active/stopped state, or any state BluOS
                            # adds later: without a positively identified external pause,
                            # another source or grouping, treat it as a stream that has
                            # stopped delivering audio and recover it like a stale one.
                            if self.missing_since is None:
                                self.missing_since = time.monotonic()
                            if time.monotonic() - self.missing_since >= RECOVERY_GRACE:
                                self.interrupted(intent, "geen werkende audiostream")
                                # Identity, grouping and source were checked on this attempt.
                                # Unlike control('play'), this bypasses a stale 'stream' state.
                                LOG.info("Brown Noise opnieuw verbinden via huidige netwerkroute")
                                player.start_stream()
                                self.missing_since = time.monotonic()
                                self.next_check = time.monotonic() + self.retry_delay
                                self.retry_delay = min(MAX_RETRY_DELAY, self.retry_delay * 2)
                self.publish(status, intent, intent["enabled"] and (
                    intent["interrupted"] or self.missing_since is not None))
            except (NoiseError, OSError) as error:
                if intent["enabled"]:
                    self.interrupted(intent, "speler tijdelijk onbereikbaar")
                    if self.missing_since is None:
                        self.missing_since = time.monotonic()
                # Log types, not request URLs: those contain the private stream token.
                cause = error.__cause__ or error
                LOG.warning("Spelercontrole/herstel mislukt (%s); volgende controle over %ss",
                            type(cause).__name__, self.retry_delay)
                self.publish(idle_snapshot(error=str(error)), intent, intent["enabled"])
                self.next_check = time.monotonic() + self.retry_delay
                self.retry_delay = min(MAX_RETRY_DELAY, self.retry_delay * 2)

    def run(self):
        while True:
            self.step()
            time.sleep(1)


def relay_health(config):
    try:
        url = f"http://127.0.0.1:{config['port']}/health"
        with LOCAL_HTTP.open(url, timeout=1) as response:
            status = json.load(response)
        return status.get("service") == SERVICE and status.get("ready") is True
    except (OSError, ValueError, urllib.error.URLError):
        return False


def status_result(config, cached=False):
    intent = read_intent()
    try:
        if cached:
            with LOCAL_HTTP.open(f"http://127.0.0.1:{config['port']}/health", timeout=2) as response:
                health = json.load(response)
            status = health.get("status") or idle_snapshot(error="Verbinden met de woonkamer…")
            status["relay_ready"] = health.get("ready", False)
            if health.get("status_session") != intent["session"]:
                status["recovering"] = intent["enabled"]
        else:
            status = Player(config).connect().snapshot()
            status["relay_ready"] = relay_health(config)
    except (NoiseError, OSError, ValueError) as error:
        status = idle_snapshot(error=str(error), relay_ready=False)
    status.update(recovery_enabled=intent["enabled"], pending_pause=intent["pending_pause"])
    status.setdefault("recovering", intent["enabled"] and (intent["interrupted"] or not status["ok"]))
    return status


def control_action(config, action):
    """Caller holds control.lock; cancel locally before any fallible player request."""
    if action == "toggle" and read_intent()["enabled"]:
        action = "pause"
    if action == "pause":
        set_intent(False, pending_pause=True)
    try:
        result = Player(config).connect().control(action)
    except (NoiseError, OSError):
        if action == "pause":
            pending = read_intent()["pending_pause"]
            return idle_snapshot(error=("Pauze wacht op verbinding; automatisch herstel staat uit." if pending
                                        else "Pauze verstuurd; de spelerstatus is tijdelijk niet beschikbaar."),
                                 recovery_enabled=False, recovering=False, pending_pause=pending)
        intent = read_intent()
        if intent["enabled"]:
            intent["interrupted"] = True
            save_intent(intent)
        raise
    intent = read_intent()
    return dict(result, recovery_enabled=intent["enabled"], recovering=False,
                pending_pause=intent["pending_pause"])


def ensure_service(config):
    if relay_health(config):
        return
    try:
        subprocess.run(["systemctl", "--user", "start", SERVICE],
                       check=True, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as error:
        raise NoiseError("De lokale streamdienst kon niet starten. Voer install.py opnieuw uit.") from error
    for _ in range(20):
        if relay_health(config):
            return
        time.sleep(0.1)
    raise NoiseError("De lokale streamdienst is niet gereed. Bekijk journalctl --user -u " + SERVICE)


def encoder_command(audio):
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-stream_loop", "-1", "-readrate", "1", "-readrate_initial_burst", "3",
        "-i", str(audio), "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "256k",
        "-metadata", "title=Brown Noise - brownnoise.com", "-write_xing", "0",
        "-flush_packets", "1", "-f", "mp3", "pipe:1",
    ]


def make_server(config, audio, host="0.0.0.0", activity=None, recovery=None):
    slots = threading.BoundedSemaphore(3)
    activity = activity or StreamActivity()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Do not log the private stream URL or one line per status poll.
            pass

        def do_HEAD(self):
            self.respond(head=True)

        def do_GET(self):
            self.respond(head=False)

        def respond(self, head):
            self.connection.settimeout(10)
            if self.path == "/health" and self.client_address[0] == "127.0.0.1":
                body = json.dumps({"service": SERVICE, "ready": audio.is_file(),
                                   "status": recovery.status if recovery else None,
                                   "status_session": recovery.status_session if recovery else None}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not head:
                    self.wfile.write(body)
                return
            if self.path != stream_path(config):
                self.send_error(404)
                return
            if head:
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.end_headers()
                return
            if not slots.acquire(blocking=False):
                self.send_error(503)
                return
            process = None
            address = self.client_address[0]
            connection = object()
            started = time.monotonic()
            sent = 0
            failed = False
            reason = "encoder_eof"

            def read_chunk():
                if not select.select([process.stdout], [], [], 15)[0]:
                    raise TimeoutError("encoder stalled")
                return process.stdout.read1(4096)

            try:
                process = subprocess.Popen(encoder_command(audio), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
                chunk = read_chunk()
                if not chunk:
                    failed = True
                    self.send_error(503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.send_header("icy-name", "Brown Noise - brownnoise.com")
                self.send_header("icy-br", "256")
                self.send_header("icy-url", "https://brownnoise.com/")
                self.end_headers()
                LOG.info("Audioverbinding geopend: speler=%s lokaal=%s", address, self.connection.getsockname()[0])
                while chunk:
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    activity.progress(connection, address)
                    chunk = read_chunk()
                failed = True  # An infinite-loop encoder must not produce EOF.
            except (BrokenPipeError, ConnectionResetError) as error:
                reason = type(error).__name__
            except OSError as error:
                failed = True
                reason = f"{type(error).__name__} errno={error.errno}"
            finally:
                activity.closed(connection, address, failed)
                exit_code = process.poll() if process is not None else None
                if process is not None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    process.stdout.close()
                slots.release()
                LOG.log(logging.WARNING if failed else logging.INFO,
                        "Audioverbinding gesloten: speler=%s reden=%s encoder_exit=%s duur=%.1fs bytes=%s",
                        address, reason, exit_code, time.monotonic() - started, sent)

    return ThreadingHTTPServer((host, config["port"]), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "play", "pause", "toggle", "prepare", "serve"))
    parser.add_argument("--cached", action="store_true", help="Read the service's cached player status")
    args = parser.parse_args()
    try:
        config = load_config()
        if args.action == "prepare":
            prepare_audio()
            result = {"ok": True}
        elif args.action == "serve":
            logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
            try:
                audio = prepare_audio()
            except NoiseError as error:
                # Report the startup failure as a service error for the journal,
                # not as a UI snapshot the shell widget would render.
                LOG.error("Starten mislukt: %s", error)
                print(f"Starten mislukt: {error}", file=sys.stderr)
                return 1
            activity = StreamActivity()
            recovery = Recovery(config, activity)
            try:
                server_context = make_server(config, audio, activity=activity, recovery=recovery)
            except OSError as error:
                LOG.error("Starten mislukt: poort %s kan niet worden gebonden (%s)",
                          config["port"], type(error).__name__)
                print(f"Starten mislukt: poort {config['port']} kan niet worden gebonden.", file=sys.stderr)
                return 1
            with server_context as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                LOG.info("Brown Noise gereed op TCP-poort %s; automatisch herstel beschikbaar", config["port"])
                try:
                    recovery.run()
                finally:
                    server.shutdown()
                    thread.join()
            return 0
        elif args.action == "status":
            result = status_result(config, args.cached)
        else:
            with lock("control.lock"):
                result = control_action(config, args.action)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    except (NoiseError, OSError) as error:
        intent = read_intent()
        print(json.dumps(idle_snapshot(error=str(error), recovery_enabled=intent["enabled"],
                                       recovering=intent["enabled"], pending_pause=intent["pending_pause"]),
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
