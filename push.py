"""Notifications from the office itself (Web Push): the keys, the devices, the encryption and the sending.

A message is encrypted for the one device it goes to (RFC 8291, RFC 8188) and signed with the office's own
key (VAPID, RFC 8292). The push service of the browser's maker passes it on and cannot read it. That needs
one package, `cryptography`. It is imported only here and only when it is needed; without it the rest of
the office works as before.
"""
import base64
import contextlib
import hashlib
import heapq
import hmac
import http.client
import importlib
import itertools
import json
import math
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

VERSION = "51.0.1"
# all that pip may install: what the package itself needs has a fixed version too, also for an older Python
PACKAGES = (f"cryptography=={VERSION}",
            'cffi==2.1.1; python_version >= "3.10"', 'cffi==2.0.0; python_version < "3.10"',
            'pycparser==3.12; python_version >= "3.11"', 'pycparser==2.23; python_version < "3.11"',
            'typing-extensions==4.16.0; python_version < "3.11"')
LIB = Path.home() / ".agent-office" / "lib"       # where install() puts it; no other module looks there
COMMAND = "python3 server.py install-push"
SUBJECT = "https://github.com/sammydeprez/agent-office"      # who sends, for the push service: never an email address
MOST = 10                    # devices
TIMEOUT = 10                 # seconds for one message, from the first look at the address to the last byte
RETRY = 10                   # seconds before the one other try
WAITING = 100                # messages in line; when there are more, the oldest goes
TTL = 4 * 3600               # how long the push service keeps a message for a device that is off
SIGNED_FOR = 12 * 3600       # has to stay under a day
TITLE, BODY = 100, 600       # characters: with 4 bytes each still well under the 4 KB that a message may be
NAMES = ("iPhone", "iPad", "Mac", "Android", "Windows", "Linux")

HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com")
UNDER = (".push.apple.com", ".notify.windows.com")
ENDPOINT_RE = re.compile(r"https://([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::443)?(/[A-Za-z0-9._~:/?&=%+@,;!$'()*-]*)")
ORIGIN_RE = re.compile(r"https?://[a-z0-9.-]{1,253}(:[0-9]{1,5})?")


class Missing(Exception):
    """The package is not there."""


class Refused(Exception):
    """Its text is safe to show on the page: it never holds an endpoint or a key."""


def crypto():
    """(ec, AESGCM, decode_dss_signature) of the package. Also finds one that was installed a moment ago."""
    if str(LIB) not in sys.path:
        sys.path.append(str(LIB))              # the last place, so that nothing in it takes the place of another module
    importlib.invalidate_caches()
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:                        # also after an update of Python, which needs other files
        raise Missing(f"The package for notifications is missing. Run `{COMMAND}`.") from None
    return ec, AESGCM, decode_dss_signature


def install():
    """Puts the package in LIB, and nowhere else. Returns "", or why it is not there. Python runs isolated (-I) and in
    an empty folder: a `pip` in the folder where you are, or in PYTHONPATH, is not the one that runs."""
    LIB.mkdir(parents=True, exist_ok=True, mode=0o700)
    look = ("import sys; lib, version = sys.argv[1:]; sys.path.insert(0, lib); import cryptography; "
            "from cryptography.hazmat.primitives.asymmetric import ec, utils; from cryptography.hazmat.primitives.ciphers import aead; "
            "sys.exit(not (cryptography.__file__.startswith(lib) and cryptography.__version__ == version))")
    with tempfile.TemporaryDirectory() as empty:
        if subprocess.run([sys.executable, "-I", "-m", "pip", "install", "--upgrade", "--no-deps", "--only-binary", ":all:", "--no-input",
                           "--disable-pip-version-check", "--target", str(LIB), *PACKAGES], cwd=empty).returncode:
            return "What pip says is above."
        if subprocess.run([sys.executable, "-I", "-c", look, str(LIB), VERSION], cwd=empty, stderr=subprocess.DEVNULL).returncode:
            return f"pip gave no error, but this Python cannot load version {VERSION} from {LIB}."
    return ""


def log(what):
    """For the output of the office: never with an address or a key in it."""
    with contextlib.suppress(OSError, ValueError):             # nobody may be reading it any more
        print(f"push: {what}", file=sys.stderr, flush=True)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text, size):
    """The bytes of a base64url text of exactly `size` bytes, or None."""
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}={0,2}", text):
        return None
    text = text.rstrip("=")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        return None
    return data if len(data) == size else None


def address(endpoint):
    """(host, path) of a push service that is known, or None. It comes from a browser and the office sends to
    it, so everything else is refused: another host, port or scheme, a user name, an IP address."""
    m = ENDPOINT_RE.fullmatch(endpoint) if isinstance(endpoint, str) and len(endpoint) <= 2000 else None
    if not m or not (m.group(1) in HOSTS or m.group(1).endswith(UNDER)):
        return None
    return m.group(1), m.group(2)


def new_key():
    """A key pair as (private, public), both as base64url."""
    ec, _, _ = crypto()
    key = ec.generate_private_key(ec.SECP256R1())
    return b64(key.private_numbers().private_value.to_bytes(32, "big")), b64(raw_public(key))


def raw_public(key):
    n = key.public_key().public_numbers()
    return b"\x04" + n.x.to_bytes(32, "big") + n.y.to_bytes(32, "big")


def private_key(text):
    ec, _, _ = crypto()
    return ec.derive_private_key(int.from_bytes(unb64(text, 32), "big"), ec.SECP256R1())


def encrypt(text, p256dh, auth, salt=None, sender=None):
    """The body of a push message: `text` (bytes) for the device with these two keys, in one record. salt and
    sender are made anew for each message; only the test with the example of RFC 8291 gives them."""
    ec, AESGCM, _ = crypto()
    salt, sender = salt or os.urandom(16), sender or ec.generate_private_key(ec.SECP256R1())
    device, own = unb64(p256dh, 65), raw_public(sender)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device))
    mac = lambda key, data: hmac.new(key, data, hashlib.sha256).digest()
    secret = mac(mac(unb64(auth, 16), shared), b"WebPush: info\0" + device + own + b"\x01")
    start = mac(salt, secret)
    key = mac(start, b"Content-Encoding: aes128gcm\0\x01")[:16]
    nonce = mac(start, b"Content-Encoding: nonce\0\x01")[:12]
    return salt + (4096).to_bytes(4, "big") + bytes([len(own)]) + own + AESGCM(key).encrypt(nonce, text + b"\x02", None)


def vapid(host, private, public, now):
    """The Authorization header: who sends this, signed for this push service and for a few hours."""
    ec, _, decode = crypto()
    from cryptography.hazmat.primitives.hashes import SHA256
    part = lambda value: b64(json.dumps(value, separators=(",", ":")).encode())
    signed = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": "https://" + host, "exp": int(now) + SIGNED_FOR, "sub": SUBJECT})
    r, s = decode(private_key(private).sign(signed.encode(), ec.ECDSA(SHA256())))
    return f"vapid t={signed}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public}"


def tidy(text, most, end=False):
    """Text for a notification: no control characters, and at most so many characters. end: the last ones."""
    text = re.sub(r"[^\S\n]|[\x00-\x09\x0b-\x1f\x7f]", " ", str(text)).encode("utf-8", "replace").decode().strip()
    if len(text) <= most:
        return text
    return "…" + text[-(most - 1):] if end else text[:most - 1] + "…"


def message(origin, title, body, path, tag, badge):
    """Declarative Web Push: an iPhone shows this by itself, and sw.js does it in a browser that does not know it.
    The number stands in two places: Safari 18.4 reads it inside `notification`, the standard and newer ones beside it."""
    number = {} if badge is None else {"app_badge": str(badge)}
    return json.dumps({"web_push": 8030, **number, "notification": {
        "title": tidy(title, TITLE) or "Agent office", "body": tidy(body, BODY), "navigate": origin + path, "tag": tag, **number}},
        ensure_ascii=False).encode()


def connect(host, end):
    """A connection that is there before `end` (time.monotonic), at the first address of the host that answers.
    http.client follows no redirect and uses no proxy."""
    context, failed = ssl.create_default_context(), socket.timeout()
    for family, kind, proto, _, where in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        left = end - time.monotonic()
        if left <= 0:
            break
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(min(left, TIMEOUT / 3))         # room for another address
            sock.connect(where)
            sock.settimeout(max(end - time.monotonic(), 0.1))
            conn = http.client.HTTPSConnection(host, 443, context=context)
            conn.sock = context.wrap_socket(sock, server_hostname=host)
            return conn
        except OSError as e:
            sock.close()
            failed = e
    raise failed


def post(endpoint, body, headers):
    """Sends one message. Returns "" when it was taken, "gone" when the device is no longer there, else what went wrong."""
    host, path = address(endpoint)
    end, over, conn, clock = time.monotonic() + TIMEOUT, threading.Event(), None, None

    def cut():
        """A timeout of a socket starts again with each byte; this ends all of it."""
        over.set()
        with contextlib.suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
    try:
        conn = connect(host, end)
        sock = conn.sock                       # http.client lets go of it before the answer is read, when that ends the connection
        clock = threading.Timer(max(end - time.monotonic(), 0), cut)
        clock.daemon = True
        clock.start()
        conn.request("POST", path, body=body, headers=headers)
        answer, said = conn.getresponse(), ""
        with contextlib.suppress(OSError, http.client.HTTPException, ValueError):      # how it went is known by now: the rest only says why
            said = answer.read(2000).decode("utf-8", "replace")
    except (OSError, http.client.HTTPException, ValueError) as e:
        if over.is_set() or isinstance(e, socket.timeout):
            return "The push service did not answer in time."
        log(f"the push service could not be reached ({type(e).__name__})")
        return "The push service could not be reached."
    finally:
        if clock:
            clock.cancel()
        if conn:
            conn.close()
    if 200 <= answer.status < 300:
        return ""
    if answer.status in (404, 410):
        return "gone"
    reason = re.search(r'"reason"\s*:\s*"([A-Za-z]{1,40})"', said)           # Apple's, such as BadJwtToken
    log(f"the push service refused it ({answer.status}{', ' + reason.group(1) if reason else ''})")
    return f"The push service refused it (error {answer.status})."


def usable(d):
    """Whether this is a device as push.json holds it."""
    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return isinstance(d, dict) and all(isinstance(d.get(k), str) for k in ("id", "endpoint", "p256dh", "auth", "origin", "name", "lastError")) \
        and address(d["endpoint"]) is not None and unb64(d["p256dh"], 65) is not None and unb64(d["auth"], 16) is not None \
        and ORIGIN_RE.fullmatch(d["origin"]) is not None and number(d.get("added")) and (d.get("lastSent") is None or number(d["lastSent"]))


class Push:
    """The devices that get notifications, in push.json with the office's key pair. That file is the only place
    where the private key and the endpoints are: they are in no answer, no log and no error."""

    def __init__(self, folder):
        self.path, self.lock = Path(folder) / "push.json", threading.RLock()
        self.private, self.public, self.devices, self.removed = "", "", [], []
        self.unread = ""             # why push.json cannot be read: then it is not written either
        self.line, self.turn, self.working, self.count = [], threading.Lock(), None, itertools.count()       # see later()
        self.wake = threading.Event()
        try:
            with open(self.path) as f:
                with contextlib.suppress(OSError):
                    os.fchmod(f.fileno(), 0o600)            # a copy that was put back can have wider rights
                saved = json.load(f)
        except FileNotFoundError:
            return
        except OSError as e:
            log(f"push.json cannot be read ({type(e).__name__})")
            self.unread = "data/push.json cannot be read. Look at who owns that file and at its rights."
            return
        except (ValueError, RecursionError):
            saved = None
        if not isinstance(saved, dict) or unb64(saved.get("private"), 32) is None or unb64(saved.get("public"), 65) is None:
            with_key = self.path.with_name("push.json.damaged")      # a device takes no message of another key, so all start anew
            try:
                self.path.replace(with_key)
                with_key.chmod(0o600)
            except OSError:
                self.unread = "data/push.json is damaged and cannot be moved away."
            return
        lists = {k: saved.get(k) if isinstance(saved.get(k), list) else [] for k in ("devices", "removed")}
        self.private, self.public = saved["private"], saved["public"]
        self.devices = [d for d in lists["devices"] if usable(d)][:MOST]
        self.removed = [i for i in lists["removed"] if isinstance(i, str)]

    def save(self):
        """Under self.lock. Raises OSError."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump({"private": self.private, "public": self.public, "devices": self.devices, "removed": self.removed[-50:]}, f)
        tmp.replace(self.path)

    def change(self, **values):
        """Sets and saves, or raises Refused and leaves all as it was. Under self.lock."""
        if self.unread:
            raise Refused(self.unread)
        before = {k: getattr(self, k) for k in values}
        self.__dict__.update(values)
        try:
            self.save()
        except OSError as e:
            self.__dict__.update(before)
            log(f"push.json could not be written ({type(e).__name__})")
            raise Refused("data/push.json could not be written. Look at the rights of that folder and at the free space on the disk.") from None

    def on(self):
        return bool(self.devices)

    def key(self):
        """The public key. The pair is made once, when it is first asked for."""
        crypto()
        with self.lock:
            if not self.public:
                private, public = new_key()
                self.change(private=private, public=public)
            return self.public

    def status(self, endpoint="", known=""):
        """What the page shows. endpoint: the address this browser has; known: the id it was given before."""
        shown = lambda d: {k: d[k] for k in ("id", "name", "added", "lastSent", "lastError")}
        key, missing, error, note = "", False, "", ""
        try:
            key = self.key()
            loaded = str(sys.modules["cryptography"].__version__)          # this Python can have one of its own, and that one wins
            if loaded != VERSION:
                note = f"The office uses version {tidy(loaded, 30)} of the package for notifications, and was tested with {VERSION}."
        except Missing:
            missing = True
        except Refused as e:
            error = str(e)
        with self.lock:
            this = next((d for d in self.devices if endpoint and d["endpoint"] == endpoint), None)
            return {"key": key, "missing": missing, "command": COMMAND, "error": error, "note": note, "this": shown(this) if this else None,
                    "others": [shown(d) for d in self.devices if d is not this],
                    "removed": known in self.removed}        # taken off the list by hand: it may not come back by itself

    def subscribe(self, body, origin):
        """Adds a device, or gives a known one its new address. `was`: its id until now. Returns its id."""
        endpoint, keys, was = body.get("endpoint"), body.get("keys"), body.get("was")
        keys = keys if isinstance(keys, dict) else {}
        p256dh, auth = keys.get("p256dh"), keys.get("auth")
        ec, _, _ = crypto()
        if not address(endpoint):
            raise Refused("The office does not know the push service of this browser.")
        if not ORIGIN_RE.fullmatch(origin or ""):
            raise Refused("The address of this page cannot be used.")
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(p256dh, 65) or b"")
        except ValueError:
            p256dh = None
        if not p256dh or unb64(auth, 16) is None:
            raise Refused("The keys of this browser cannot be used.")
        name = body.get("name") if body.get("name") in NAMES else "Device"
        self.key()                    # no device without the pair in the file
        with self.lock:
            old = next((d for d in self.devices if d["endpoint"] == endpoint), None) or \
                next((d for d in self.devices if d["id"] == was), None) or {}
            rest = [d for d in self.devices if d["endpoint"] != endpoint and d["id"] not in (old.get("id"), was)]
            if len(rest) >= MOST:
                raise Refused(f"There are {MOST} devices already. Remove one first.")
            device = {"id": old.get("id") or secrets.token_hex(6), "endpoint": endpoint, "p256dh": p256dh, "auth": auth, "origin": origin,
                      "name": name, "added": old.get("added") or time.time(), "lastSent": old.get("lastSent"), "lastError": ""}
            self.change(devices=[*rest, device])
            return device["id"]

    def remove(self, did):
        with self.lock:
            if not any(d["id"] == did for d in self.devices):
                raise Refused("That device is not on the list.")
            self.change(devices=[d for d in self.devices if d["id"] != did], removed=[*self.removed, did][-50:])

    def note(self, device, result):
        """Keeps how sending went, unless the device got another address or was removed meanwhile."""
        with self.lock:
            now = next((d for d in self.devices if d["id"] == device["id"] and d["endpoint"] == device["endpoint"]), None)
            if not now:
                return False
            if result == "gone":
                changed = [d for d in self.devices if d is not now]
            else:
                changed = [{**d, "lastError": result, **({} if result else {"lastSent": time.time()})} if d is now else d for d in self.devices]
            try:
                self.change(devices=changed)
            except Refused:
                self.devices = changed        # the file cannot be written: it holds until a restart
            return True

    def deliver(self, device, title, body, path, urgent, tag, badge):
        """Sends one message to one device: "" when it was taken, "gone", or what went wrong."""
        try:
            headers = {"TTL": str(TTL), "Urgency": "high" if urgent else "normal", "Content-Encoding": "aes128gcm",
                       "Content-Type": "application/octet-stream",
                       "Authorization": vapid(address(device["endpoint"])[0], self.private, self.public, time.time())}
            result = post(device["endpoint"], encrypt(message(device["origin"], title, body, path, tag, badge), device["p256dh"], device["auth"]), headers)
        except Missing as e:
            result = str(e)
        except Exception as e:               # whatever it is, the text of an error can hold the address
            log(f"a message could not be made or sent ({type(e).__name__})")
            result = "The message could not be made or sent."
        return result

    def tell(self, title, body, path="/#inbox", urgent=False, tag="", badge=lambda: None):
        """Sends to every device, one after the other, in a thread apart: nobody waits for a push service. A device that
        failed the last time comes after the others. badge: counts what waits, also there."""
        tag = tag or secrets.token_hex(6)         # the same message twice, after a lost answer, is shown once

        def one(device, number, again=True):
            with self.lock:
                if not any(d["id"] == device["id"] and d["endpoint"] == device["endpoint"] for d in self.devices):
                    return
            result = self.deliver(device, title, body, path, urgent, tag, number)
            if self.note(device, result) and result not in ("", "gone") and again:
                self.later(RETRY, lambda: one(device, number, False))

        def everyone():
            try:
                number = badge()
            except Exception:                    # a notification without a number is better than none
                number = None
            for device in sorted(self.devices, key=lambda d: bool(d["lastError"])):
                one(device, number)
        self.later(0, everyone)

    def later(self, seconds, job):
        """Puts a job in line for the one worker, which is there only while there is something to do."""
        with self.turn:
            if len(self.line) >= WAITING:
                heapq.heappop(self.line)
            heapq.heappush(self.line, (time.monotonic() + seconds, next(self.count), job))
            if not self.working:
                self.working = threading.Thread(target=self.work, daemon=True)
                try:
                    self.working.start()
                except Exception as e:           # no room for a thread: the next message tries again, with this one in line
                    self.working = None
                    log(f"nothing can be sent now ({type(e).__name__})")
        self.wake.set()

    def work(self):
        try:
            self.empty_line()
        finally:                                 # whatever ended it, the next message starts another one
            with self.turn:
                if self.working is threading.current_thread():
                    self.working = None

    def empty_line(self):
        while True:
            self.wake.clear()
            with self.turn:
                if not self.line:
                    self.working = None
                    return
                wait = self.line[0][0] - time.monotonic()
                job = heapq.heappop(self.line)[2] if wait <= 0 else None
            if not job:
                self.wake.wait(wait)
                continue
            try:
                job()
            except BaseException as e:           # the next one still has its turn
                log(f"a message was not sent ({type(e).__name__})")

    def test(self, did, badge=lambda: None):
        """Sends a test to one device and waits for the answer. Raises Refused with what went wrong."""
        device = next((d for d in self.devices if d["id"] == did), None)
        if not device:
            raise Refused("That device is not on the list.")
        result = self.deliver(device, "Agent office", "Test: notifications work.", "/#inbox", True, secrets.token_hex(6), badge())
        self.note(device, result)
        if result:
            raise Refused("This device can no longer be reached at the address it gave. Turn it on again." if result == "gone" else result)


class DemoPush:
    """Made-up devices: nothing is stored and nothing is sent."""

    def __init__(self):
        now = time.time()
        self.this, self.others = None, [
            {"id": "d1", "name": "iPhone", "added": now - 9 * 86400, "lastSent": now - 2 * 3600, "lastError": ""},
            {"id": "d2", "name": "Mac", "added": now - 30 * 86400, "lastSent": now - 3 * 86400,
             "lastError": "The push service did not answer in time."}]

    def on(self):
        return False

    def status(self, endpoint="", known=""):
        return {"demo": True, "key": "demo", "missing": False, "command": COMMAND, "error": "", "note": "", "this": self.this, "others": self.others, "removed": False}

    def subscribe(self, body, origin):
        name = body.get("name") if body.get("name") in NAMES else "Device"
        self.this = {"id": "d0", "name": name, "added": time.time(), "lastSent": None, "lastError": ""}
        return "d0"

    def remove(self, did):
        self.this = None if did == "d0" else self.this
        self.others = [d for d in self.others if d["id"] != did]

    def test(self, did, badge=None):
        if self.this:
            self.this = {**self.this, "lastSent": time.time()}
