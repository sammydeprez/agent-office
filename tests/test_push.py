"""Tests of the notifications of the app (push.py). No push leaves this computer: a fake push service takes them.

Most need the package `cryptography`, and are skipped without it. To run them, put it in a folder of its own:

    python3 -m pip install --only-binary :all: --target /tmp/push-lib cryptography==51.0.1
    PYTHONPATH=/tmp/push-lib python3 -m unittest tests.test_push
"""
import contextlib
import datetime
import hashlib
import hmac
import http.client
import io
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import push  # noqa: E402
import server  # noqa: E402
from pm import config, store  # noqa: E402
from tests.test_server import OfficeOverHttp  # noqa: E402

HERE = Path(__file__).resolve().parent.parent
push.LIB = Path("/nonexistent/agent-office-lib")          # never the real one
try:
    push.crypto()
    READY = True
except push.Missing:
    READY = False
needs_package = unittest.skipUnless(READY, "the package cryptography is not here; the top of tests/test_push.py says how to run this")
APPLE = "https://web.push.apple.com/"


def setUpModule():
    server.load_config(Path("/nonexistent/config.json"))


class Phone:
    """A device: its keys, and what it reads in a message."""

    def __init__(self):
        ec, _, _ = push.crypto()
        self.key, self.secret = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
        self.keys = {"p256dh": push.b64(push.raw_public(self.key)), "auth": push.b64(self.secret)}

    def read(self, body):
        """RFC 8291 from the other side, written out on its own."""
        ec, AESGCM, _ = push.crypto()
        salt, size, length = body[:16], int.from_bytes(body[16:20], "big"), body[20]
        sender, sealed = body[21:21 + length], body[21 + length:]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))

        def hkdf(salt, secret, info, n):
            return hmac.new(hmac.new(salt, secret, hashlib.sha256).digest(), info + b"\x01", hashlib.sha256).digest()[:n]
        secret = hkdf(self.secret, shared, b"WebPush: info\0" + push.raw_public(self.key) + sender, 32)
        assert size == 4096 and len(sealed) <= size
        text = AESGCM(hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)).decrypt(
            hkdf(salt, secret, b"Content-Encoding: nonce\0", 12), sealed, None)
        assert text[-1:] == b"\x02"
        return text[:-1]


class Service(BaseHTTPRequestHandler):
    """The push service. server.says: path -> (status, body), a list of those, an Event to wait for, or a
    text after which a byte comes now and then, without an end."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), body))
        says = self.server.says.get(self.path, (201, b""))
        if isinstance(says, list):
            says = says.pop(0) if len(says) > 1 else says[0]
        if isinstance(says, threading.Event):
            says.wait(20)
            says = (201, b"")
        if isinstance(says, str):
            with contextlib.suppress(OSError):
                self.wfile.write(says.encode())
                for _ in range(60):
                    self.wfile.write(b"H")
                    time.sleep(0.05)
            return
        self.send_response(says[0])
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", str(len(says[1])))
        with contextlib.suppress(OSError):        # the office may have hung up by now
            self.end_headers()
            self.wfile.write(says[1])

    def log_message(self, *args):
        pass


def until(test, ready, what="it did not happen"):
    end = time.time() + 10
    while not ready():
        test.assertLess(time.time(), end, what)
        time.sleep(0.01)


class WithService(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.service.got, self.service.says, self.hosts = [], {}, []
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)

        def connect(host, end):
            self.hosts.append(host)
            conn = http.client.HTTPConnection("127.0.0.1", self.service.server_port, timeout=10)
            conn.connect()
            return conn
        for name, value in (("connect", connect), ("RETRY", 0.05)):
            patch = mock.patch.object(push, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def add(self, office, name="a", **more):
        phone = Phone()
        phone.path = "/" + name
        phone.id = office.subscribe({"endpoint": APPLE + name, "keys": phone.keys, "name": "iPhone", **more}, "https://office.example")
        return phone

    def read(self, phone):
        return [json.loads(phone.read(body)) for path, _, body in list(self.service.got) if path == phone.path]


class EndpointTest(unittest.TestCase):
    def test_only_the_push_services_of_the_browsers(self):
        for good in (APPLE + "QOa_b-c", "https://fcm.googleapis.com/fcm/send/x:APA91", "https://fcm.googleapis.com:443/x",
                     "https://updates.push.services.mozilla.com/wpush/v2/x", "https://wns2-am3p.notify.windows.com/w/?token=a%2fb"):
            self.assertIsNotNone(push.address(good), good)
        for bad in ("http://web.push.apple.com/x", "https://web.push.apple.com.evil.example/x", "https://push.apple.com.evil.example/x",
                    "https://evilpush.apple.com/x", "https://push.apple.com/x", "https://.push.apple.com/x", "https://x.fcm.googleapis.com/x",
                    "https://web.push.apple.com@evil.example/x", "https://a:b@web.push.apple.com/x", "https://web.push.apple.com:8443/x",
                    "https://web.push.apple.com:443@evil.example/", "https://evil.example\\@web.push.apple.com/x", "https://[::1]/x",
                    "https://[::ffff:127.0.0.1]/.push.apple.com", "https://127.0.0.1/x", "https://localhost/x", "https://web.push.apple.com./x",
                    "https://evil.example/.push.apple.com", "https://evil.example#.push.apple.com/", "https://evil.example?.push.apple.com/",
                    "https://web.push.apple.com/a b", "https://web.push.apple.com/a\r\nX: y", "https://web.push.apple.com/x\n",
                    " https://web.push.apple.com/x", "https://web.push.apple.com/" + "x" * 2000, "https://web.push.apple.com/#x", "", None, 5, ["x"]):
            self.assertIsNone(push.address(bad), bad)


@needs_package
class CryptoTest(unittest.TestCase):
    def test_the_example_of_rfc_8291(self):
        device = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
        made = push.encrypt(b"When I grow up, I want to be a watermelon", device, "BTBZMqHH6r4Tts7J_aSIgg",
                            push.unb64("DGv6ra1nlYgDCS1FRnbzlw", 16), push.private_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"))
        self.assertEqual(push.b64(made), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                                         "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_a_device_reads_what_was_made_for_it_only(self):
        phone, other = Phone(), Phone()
        one, two = (push.encrypt("één ❯ 1. Yes".encode(), phone.keys["p256dh"], phone.keys["auth"]) for _ in range(2))
        self.assertEqual(phone.read(one).decode(), "één ❯ 1. Yes")
        self.assertNotEqual((one[:16], one[21:86]), (two[:16], two[21:86]))        # a new salt and key each time
        with self.assertRaises(Exception):
            other.read(one)

    def test_the_signature_names_this_service_the_repository_and_an_end(self):
        ec, _, _ = push.crypto()
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        from cryptography.hazmat.primitives.hashes import SHA256
        private, public = push.new_key()
        token, key = push.vapid("web.push.apple.com", private, public, 1000.5)[len("vapid t="):].split(", k=")
        head, claims, signature = token.split(".")
        part = lambda text: json.loads(push.base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        self.assertEqual((key, part(head)), (public, {"typ": "JWT", "alg": "ES256"}))
        self.assertEqual(part(claims), {"aud": "https://web.push.apple.com", "exp": 1000 + 12 * 3600, "sub": "https://github.com/sammydeprez/agent-office"})
        raw = push.unb64(signature, 64)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64(public, 65)).verify(
            encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(SHA256()))


@needs_package
class ConnectTest(unittest.TestCase):
    def test_only_to_the_host_that_the_certificate_names_and_past_an_address_that_is_dead(self):
        ec, _, _ = push.crypto()
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "web.push.apple.com")])
        now = datetime.datetime.now(datetime.timezone.utc)
        made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(5) \
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)) \
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("web.push.apple.com")]), False).sign(key, hashes.SHA256())
        with tempfile.TemporaryDirectory() as tmp:
            file, private = Path(tmp) / "cert.pem", Path(tmp) / "key.pem"
            file.write_bytes(made.public_bytes(serialization.Encoding.PEM))
            private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(file, private)
            service = ThreadingHTTPServer(("127.0.0.1", 0), Service)
            service.got, service.says, service.handle_error = [], {}, lambda *a: None
            service.socket = context.wrap_socket(service.socket, server_side=True)
            threading.Thread(target=service.serve_forever, daemon=True).start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            closed = socket.socket()
            closed.bind(("127.0.0.1", 0))                       # nothing listens there: a Mac lets such a call wait
            self.addCleanup(closed.close)
            where = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", at) for at in (closed.getsockname(), service.server_address)]
            trusts = lambda real=ssl.create_default_context: real(cafile=str(file))
            log = io.StringIO()
            with mock.patch.object(push.socket, "getaddrinfo", return_value=where), contextlib.redirect_stderr(log), \
                    mock.patch.object(push, "TIMEOUT", 1.5):
                self.assertEqual(push.post(APPLE + "a", b"x", {}), "The push service could not be reached.")          # nobody vouches for it
                with mock.patch.object(push.ssl, "create_default_context", trusts):
                    self.assertEqual(push.post("https://other.push.apple.com/a", b"x", {}), "The push service could not be reached.")
                    self.assertEqual(service.got, [])
                    self.assertEqual(push.post(APPLE + "a", b"x", {}), "")
                    # such an answer takes the socket out of the connection before it is read
                    for start in ("HTTP/1.1 500 x\r\nConnection: close\r\n\r\n", "HTTP/1.0 500 x\r\n\r\n", "HTTP/1.1 500 x\r\nContent-Length: 900\r\n\r\n"):
                        service.says["/drips"], started = start, time.time()
                        with mock.patch.object(push, "TIMEOUT", 0.6):
                            self.assertEqual(push.post(APPLE + "drips", b"x", {}), "The push service refused it (error 500).", start)
                        self.assertLess(time.time() - started, 1.5, start)
                    del service.got[1:]
                    with mock.patch.object(push, "TIMEOUT", 0):
                        self.assertEqual(push.post(APPLE + "a", b"x", {}), "The push service did not answer in time.")
            self.assertEqual([(path, headers["Host"]) for path, headers, _ in service.got], [("/a", "web.push.apple.com")])
            self.assertEqual(log.getvalue().count("SSLCertVerificationError"), 2)


class MessageTest(unittest.TestCase):
    def test_the_longest_message_fits_in_one_record(self):
        for text in ("😀" * 5000, '"\\' * 5000, "\ud83d" * 5000, "\n\x00\t" * 5000):
            made = push.message("https://" + "a" * 250 + ":65535", text, text, "/#inbox/" + "a" * 12, "a" * 12, 12345)
            self.assertLess(len(made), 3500)
            self.assertEqual(json.loads(made)["web_push"], 8030)

    def test_it_is_declarative_web_push(self):
        self.assertEqual(json.loads(push.message("https://o.example", "t", "b", "/#inbox/q1", "q1", 0)), {"web_push": 8030, "app_badge": "0",
                         "notification": {"title": "t", "body": "b", "navigate": "https://o.example/#inbox/q1", "tag": "q1", "app_badge": "0"}})
        self.assertNotIn("app_badge", json.loads(push.message("https://o.example", "t", "b", "/#inbox", "q1", None)))


@needs_package
class DevicesTest(WithService):
    def test_a_message_arrives(self):
        office = push.Push(self.tmp)
        phone = self.add(office)
        office.tell("shop stopped", "Proceed?", "/#inbox/q1", True, "q1", lambda: 3)
        until(self, lambda: office.devices[0]["lastSent"])
        path, headers, _ = self.service.got[0]
        self.assertEqual((path, headers["TTL"], headers["Urgency"], headers["Content-Encoding"]), ("/a", "14400", "high", "aes128gcm"))
        self.assertEqual(self.hosts, ["web.push.apple.com"])
        self.assertEqual(self.read(phone)[0]["notification"], {"title": "shop stopped", "body": "Proceed?", "tag": "q1", "app_badge": "3",
                                                               "navigate": "https://office.example/#inbox/q1"})

    def test_a_device_that_is_gone_goes_and_another_error_is_kept_and_tried_once_more(self):
        office = push.Push(self.tmp)
        phones = {name: self.add(office, name) for name in ("gone", "never", "refuses", "recovers", "moved", "fine")}
        self.service.says = {"/gone": (410, b""), "/never": (404, b""), "/refuses": (403, b'{"reason":"BadJwtToken"}'), "/moved": (307, b""),
                             "/recovers": [(500, b"see https://web.push.apple.com/recovers"), (201, b"")]}
        office.tell("t", "b")
        by = lambda: {d["id"]: d for d in office.devices}
        count = lambda name: sum(1 for path, _, _ in self.service.got if path == "/" + name)
        until(self, lambda: count("refuses") == count("moved") == count("recovers") == 2 and by()[phones["recovers"].id]["lastSent"])
        until(self, lambda: len(office.devices) == 4)
        self.assertEqual(by()[phones["refuses"].id]["lastError"], "The push service refused it (error 403).")
        self.assertEqual(by()[phones["moved"].id]["lastError"], "The push service refused it (error 307).")
        self.assertEqual((by()[phones["recovers"].id]["lastError"], by()[phones["fine"].id]["lastError"]), ("", ""))
        time.sleep(0.2)
        self.assertEqual([count(n) for n in ("gone", "never", "refuses", "recovers", "moved", "fine")], [1, 1, 2, 2, 2, 1])
        self.assertNotIn("/elsewhere", [path for path, _, _ in self.service.got])           # no redirect is followed
        self.assertEqual({d["id"] for d in push.Push(self.tmp).devices}, set(by()))

    def test_a_slow_or_broken_device_holds_up_nobody_for_long(self):
        office, slow = push.Push(self.tmp), threading.Event()
        self.addCleanup(slow.set)
        self.add(office, "slow")
        self.add(office, "drips")
        broken = self.add(office, "broken")
        next(d for d in office.devices if d["id"] == broken.id)["p256dh"] = push.b64(b"\x04" + b"\x01" * 64)       # no point on the curve
        fine = self.add(office, "fine")
        self.service.says = {"/slow": slow, "/drips": "H"}
        error = lambda name: next(d["lastError"] for d in office.devices if d["endpoint"].endswith(name))
        with mock.patch.object(push, "TIMEOUT", 0.3):                       # for the whole push, however many bytes come
            started = time.time()
            office.tell("t", "b", badge=lambda: time.sleep(0.2))
            self.assertLess(time.time() - started, 0.15)                    # nor does the count hold up the office
            until(self, lambda: self.read(fine))
            self.assertLess(time.time() - started, 2)
            self.assertEqual([error(n) for n in ("slow", "drips")], ["The push service did not answer in time."] * 2)
            self.assertEqual(error("broken"), "The message could not be made or sent.")
            until(self, lambda: not office.working)
            first = len(self.service.got)
            office.tell("t", "b")                                           # one that failed the last time comes after the others
            until(self, lambda: len(self.service.got) > first)
            self.assertEqual(self.service.got[first][0], "/fine")
            until(self, lambda: not office.working)

    def test_one_worker_and_a_line_with_an_end(self):
        office, slow = push.Push(self.tmp), threading.Event()
        self.addCleanup(slow.set)
        phone = self.add(office, "slow")
        self.service.says = {"/slow": [slow, (201, b"")]}
        before = threading.active_count()
        office.tell("first", "b")
        until(self, lambda: self.service.got)
        for n in range(3 * push.WAITING):
            office.tell(str(n), "b")
        self.assertLessEqual(len(office.line), push.WAITING)
        self.assertLessEqual(threading.active_count() - before, 3)          # the worker, its clock, and the service's own
        slow.set()
        until(self, lambda: not office.working)
        titles = [m["notification"]["title"] for m in self.read(phone)]
        self.assertEqual(titles, ["first", *map(str, range(2 * push.WAITING, 3 * push.WAITING))])       # the oldest went

    def test_no_error_stops_the_line(self):
        office = push.Push(self.tmp)
        phone = self.add(office)
        with mock.patch.object(push.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")), contextlib.redirect_stderr(io.StringIO()):
            office.tell("first", "b")                                       # the office itself goes on
        self.assertIsNone(office.working)
        for error in (KeyboardInterrupt, SystemExit, MemoryError):
            office.tell("t", "b", badge=mock.Mock(side_effect=error))
        with mock.patch.object(push, "log", side_effect=BrokenPipeError), mock.patch.object(threading, "excepthook"):
            office.later(0, mock.Mock(side_effect=ValueError))              # what ends the worker leaves the place free
            until(self, lambda: not office.working)
        office.tell("last", "b")
        until(self, lambda: not office.working and any(m["notification"]["title"] == "last" for m in self.read(phone)))
        self.assertEqual(self.read(phone)[0]["notification"]["title"], "first")

    def test_a_late_answer_about_an_old_address_does_not_touch_the_new_one(self):
        office = push.Push(self.tmp)
        phone = self.add(office, "old")
        before = office.devices[0]
        self.assertEqual(self.add(office, "new", was=phone.id).id, phone.id)
        self.assertFalse(office.note(before, "gone"))
        self.assertEqual([d["endpoint"] for d in office.devices], [APPLE + "new"])

    def test_two_subscribes_at_once(self):
        office, start, failed = push.Push(self.tmp), threading.Barrier(8), []

        def one(n):
            start.wait()
            try:
                self.add(office, f"d{n // 2}")                             # each address twice
            except Exception as e:
                failed.append(e)
        threads = [threading.Thread(target=one, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((failed, len(office.devices)), ([], 4))
        self.assertEqual(sorted(d["endpoint"] for d in push.Push(self.tmp).devices), [f"{APPLE}d{n}" for n in range(4)])

    def test_at_most_ten_and_only_with_real_keys(self):
        office = push.Push(self.tmp)
        first = [self.add(office, str(n)) for n in range(10)][0]
        with self.assertRaisesRegex(push.Refused, "10 devices already"):
            self.add(office, "more")
        self.add(office, "other", was=first.id)                             # in the place of a known one
        self.assertEqual(len(office.devices), 10)
        phone = Phone()
        for change in ({"keys": None}, {"keys": {**phone.keys, "auth": "short"}}, {"keys": {**phone.keys, "p256dh": push.b64(b"\x04" + b"\x01" * 64)}},
                       {"endpoint": "https://evil.example/x"}):
            with self.assertRaises(push.Refused):
                push.Push(self.tmp / "b").subscribe({"endpoint": APPLE + "x", "keys": phone.keys, **change}, "https://office.example")
        with self.assertRaises(push.Refused):
            push.Push(self.tmp / "b").subscribe({"endpoint": APPLE + "x", "keys": phone.keys}, "https://office.example/path")

    def test_the_file_is_private_and_the_key_is_made_once(self):
        office = push.Push(self.tmp)
        self.add(office)
        file = self.tmp / "push.json"
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        again = push.Push(self.tmp)
        self.assertEqual((again.key(), again.private), (office.key(), office.private))
        self.assertEqual(again.status()["note"], "")
        with mock.patch("cryptography.__version__", "45.0.7"):              # this Python had one of its own
            self.assertEqual((again.status()["note"], again.status()["missing"]),
                             (f"The office uses version 45.0.7 of the package for notifications, and was tested with {push.VERSION}.", False))
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])
        file.chmod(0o644)                                                   # as a copy that was put back can be
        push.Push(self.tmp)
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)

    def test_a_damaged_file(self):
        office = push.Push(self.tmp)
        self.add(office)
        file = self.tmp / "push.json"
        good = json.loads(file.read_text())
        for text in ("{", "[]", "null", "[" * 200000, '{"private": ' + "[" * 200000, json.dumps({**good, "private": "x"}), json.dumps({**good, "public": None}), "\x00\x01"):
            file.write_text(text)
            fresh = push.Push(self.tmp)
            self.assertEqual((fresh.devices, fresh.unread), ([], ""), text)
            self.assertEqual((self.tmp / "push.json.damaged").read_text(), text)       # kept, to look at
            self.assertNotEqual(fresh.key(), good["public"])
        # one bad entry does not take the others along, and never sends to an address that is not allowed
        bad = [{**good["devices"][0], **change} for change in ({"endpoint": "https://evil.example/x"}, {"origin": "javascript:x"}, {"id": 5}, {"added": "x"})]
        file.write_text(json.dumps({**good, "devices": [*bad, None, 3, *good["devices"]], "removed": "x"}))
        self.assertEqual(push.Push(self.tmp).devices, good["devices"])

    @unittest.skipIf(os.getuid() == 0, "root reads every file")
    def test_a_file_that_cannot_be_read_is_left_alone(self):
        file = self.tmp / "push.json"
        self.add(push.Push(self.tmp))
        file.chmod(0)
        office = push.Push(self.tmp)
        self.assertIn("cannot be read", office.status()["error"])
        with self.assertRaises(push.Refused):
            self.add(office, "b")
        file.chmod(0o600)
        self.assertEqual(len(push.Push(self.tmp).devices), 1)

    def test_one_removed_by_hand_is_known_as_removed_and_one_that_was_gone_is_not(self):
        office = push.Push(self.tmp)
        by_hand, gone = self.add(office, "a"), self.add(office, "b")
        office.remove(by_hand.id)
        self.service.says = {"/b": (410, b"")}
        with self.assertRaisesRegex(push.Refused, "Turn it on again"):
            office.test(gone.id)
        office = push.Push(self.tmp)
        self.assertEqual((office.devices, office.status("", by_hand.id)["removed"], office.status("", gone.id)["removed"]), ([], True, False))


class MissingTest(unittest.TestCase):
    def test_without_the_package_all_else_works_and_the_page_says_what_to_do(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, {"cryptography": None}), \
                mock.patch.dict(sys.modules, {m: None for m in list(sys.modules) if m.startswith("cryptography.")}):
            state = server.State(Path(tmp), data_dir=Path(tmp) / "data", state_dir=Path(tmp) / "state")
            state.herdr = False
            self.assertIn("agents", state.get())
            says = state.push_do("/api/push", {}, "http://127.0.0.1:1")
            self.assertEqual((says["ok"], says["missing"], says["key"], says["command"]), (True, True, "", "python3 server.py install-push"))
            says = state.push_do("/api/push/subscribe", {"endpoint": APPLE}, "http://127.0.0.1:1")
            self.assertFalse(says["ok"])
            self.assertIn("python3 server.py install-push", says["error"])
            self.assertFalse((Path(tmp) / "data" / "push.json").exists())

    def test_nothing_imports_it_at_the_start(self):
        code = "import sys, server; print(any(m.startswith('cryptography') for m in sys.modules), str(server.push.LIB) in sys.path)"
        done = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.split(), ["False", "False"], done.stderr)

    def fake(self, lib, version=None):
        """A folder with a package that can be imported as the real one."""
        shutil.rmtree(Path(lib) / "cryptography", ignore_errors=True)
        part = Path(lib) / "cryptography" / "hazmat" / "primitives"
        for folder, name, text in ((part / "asymmetric", "ec.py", ""), (part / "asymmetric", "utils.py", "decode_dss_signature = None"),
                                   (part / "ciphers", "aead.py", "AESGCM = None")):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        (part.parent.parent / "__init__.py").write_text(f"__version__ = {version or push.VERSION!r}")

    def test_install_and_uninstall(self):
        real, commands = subprocess.run, []

        def run(command, **more):
            """pip is played, and what looks whether it worked is not."""
            commands.append((command, more))
            if "pip" not in command:
                return real(command, **more)
            self.assertEqual((os.listdir(more["cwd"]), Path(more["cwd"]) == push.LIB), ([], False))
            pip()
            return mock.Mock(returncode=code)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(push, "LIB", Path(tmp) / "lib"), \
                mock.patch.object(push.subprocess, "run", side_effect=run), \
                mock.patch.object(sys, "argv", ["server.py", "install-push"]), contextlib.redirect_stdout(io.StringIO()) as said:
            for code, pip in ((1, lambda: None), (0, lambda: None), (0, lambda: self.fake(push.LIB, "45.0.7"))):       # pip says no; it did nothing; an old one
                with self.assertRaises(SystemExit) as stopped:
                    server.main()
                self.assertIn("not installed", str(stopped.exception))
                self.assertEqual(said.getvalue(), "")
            code, pip = 0, lambda: self.fake(push.LIB)
            server.main()
            self.assertIn(f"The package is in {push.LIB}", said.getvalue())
            command = commands[0][0]
            self.assertEqual(command[:5], [sys.executable, "-I", "-m", "pip", "install"])
            self.assertEqual(command[command.index("--target") + 1], str(push.LIB))
            self.assertEqual(command[command.index("--only-binary") + 1], ":all:")
            self.assertIn("--no-deps", command)                             # nothing comes along that is not named with its version
            for package in command[-len(push.PACKAGES):]:
                self.assertRegex(package, r"^[a-z-]+==[\d.]+(; python_version (<|>=) \"3\.\d+\")?$")
            with mock.patch.object(server, "write_settings"), mock.patch.object(server, "write_codex_hooks"), mock.patch.object(server, "write_agy_hooks"), \
                    mock.patch.object(server, "REMOTE_FILE", Path(tmp) / "r"), mock.patch.object(server, "UNIT", Path(tmp) / "u"), \
                    mock.patch.object(server.Path, "home", return_value=Path(tmp)), mock.patch.object(server.subprocess, "run"):
                server.uninstall()
            self.assertIn(f"still in {push.LIB}", said.getvalue())
            self.assertTrue(push.LIB.is_dir())

    def test_a_pip_in_the_current_folder_does_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "repo"
            (planted / "pip").mkdir(parents=True)
            (planted / "pip" / "__init__.py").write_text("")
            (planted / "pip" / "__main__.py").write_text(f"open({str(Path(tmp) / 'ran')!r}, 'w')")
            done = subprocess.run([sys.executable, str(HERE / "server.py"), "install-push"], cwd=planted, capture_output=True, text=True, timeout=60,
                                  env={**os.environ, "HOME": tmp, "PYTHONPATH": str(planted), "PIP_NO_INDEX": "1"})      # the real one finds nothing
            self.assertFalse((Path(tmp) / "ran").exists())
            self.assertNotEqual(done.returncode, 0)
            self.assertNotIn("The package is in", done.stdout)


class App:
    """Takes the place of push.Push: what the app was told."""

    def __init__(self, devices=True):
        self.told, self.devices = [], devices

    def on(self):
        return self.devices

    def tell(self, title, body, path="/#inbox", urgent=False, tag="", badge=None):
        self.told.append((title, body, path, urgent))


PROMPT = "● Bash(rm x)\n────────────\n Bash command\n  rm x\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No"
TRUST = "Do you trust this?\n ❯ 1. Yes, I trust this folder\n   2. No, exit"
item = lambda name="shop", kind="blocked", screen=PROMPT, **more: {"id": name + "1", "name": name, "kind": kind, "screen": screen, "pushSecret": "s", **more}
NTFY = "https://ntfy.invalid/x"


class MomentsTest(unittest.TestCase):
    """Every moment reaches ntfy and the app, each only when it is on."""

    def setUp(self):
        patch = mock.patch.dict(server.CONFIG["notify"], ntfy_url=NTFY, group_seconds=20, quiet=[], digest_at="", morning_at="",
                                detail=False, actions=False, link="", push_detail=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.notify = server.CONFIG["notify"]

    def both(self, ntfy=True, app=True):
        self.notify["ntfy_url"] = NTFY if ntfy else ""
        n = server.Notifier(App(app))
        n.ntfy = []
        n.deliver, n.deliver_prompt = n.ntfy.append, lambda i: n.ntfy.append("prompt " + i["name"])
        return n

    at = staticmethod(lambda clock: time.mktime(time.localtime()[:3] + (*map(int, clock.split(":")), 0, 0, 0, -1)))

    def test_each_moment_with_either_or_both(self):
        figures = lambda: {"tickets": 3, "failed": 1, "open": 2, "cost": None}
        night = lambda: {"passed": [1], "failed": [], "asked": 2, "spend": 3}
        self.notify.update(digest_at="18:00", morning_at="07:00")
        noon, digest = self.at("12:00"), "Today: 3 tickets touched, 1 reports failed or blocked, 2 open questions."
        morning = "Last night: 1 tickets ended on a pass, 0 on a fail or block, 2 questions for you, $3 at API prices."

        def queued(*args, **more):
            def do(n):
                n.queue(*args, noon, **more)
                n.tick(noon + 21, figures, night)
            return do

        def asked(i):
            def do(n):
                with mock.patch.object(server.time, "time", return_value=noon):
                    n.question(i, 1)
                n.tick(noon + 21, figures, night)
            return do
        waits, says = "An agent is waiting for you.", "\n".join
        for do, ntfy, app in (
                (asked(item()), waits, ("shop stopped on a prompt", says(["Do you want to proceed?", "Bash command", "rm x", "❯ 1. Yes", "2. No"]), "/#inbox/shop1", True)),
                (asked(item(kind="reply", screen="❯ fix it\n\n● Done.\n\nShall I merge it?")), waits,
                 ("shop is waiting for your reply", "Shall I merge it?\n● Done.", "/#inbox/shop1", True)),
                (asked(item(screen=TRUST)), waits, ("shop waits in Herdr", "It can only go on after an answer in its own terminal, on the computer.", "/#inbox/shop1", True)),
                (queued("An agent has been working.", "shop has been working."), "An agent has been working.", ("Agent office", "shop has been working.", "/#inbox", False)),
                (queued("Follow-ups: 2 new", "Follow-ups: 2 new"), "Follow-ups: 2 new", ("Agent office", "Follow-ups: 2 new", "/#inbox", False)),
                (lambda n: n.tick(self.at("18:01"), figures, night), digest, ("Agent office", digest, "/#inbox", False)),
                (lambda n: n.tick(self.at("07:01"), figures, night), morning, ("Agent office", morning, "/#inbox", False))):
            for ntfy_on, app_on in ((True, True), (True, False), (False, True), (False, False)):
                n = self.both(ntfy_on, app_on)
                do(n)
                self.assertEqual((n.ntfy, n.app.told), ([ntfy] if ntfy_on else [], [app] if app_on else []), (ntfy, ntfy_on, app_on))

    def test_the_question_comes_first_and_then_the_choices(self):
        choices = [f"{n}. {name}" for n, name in enumerate(("Postgres", "SQLite", "MySQL", "DuckDB", "Type something.", "Chat about this"), 1)]
        explained = [l for c in choices[:4] for l in ("   " + c, "      It is " + "good " * 20)]
        menu = "\n".join(["─" * 30, "  Which database should the shop", "  use for orders?", "", " ❯ " + explained[0].strip(), *explained[1:], *("   " + c for c in choices[4:])])
        title, body = server.app_question(item(screen=menu))
        self.assertEqual(body.split("\n")[:2], ["Which database should the shop use for orders?", "❯ 1. Postgres"])
        self.assertLessEqual(len(body), push.BODY)
        for choice in choices:
            self.assertIn(choice, body)
        long = server.app_question(item(screen=PROMPT.replace("rm x", "\n".join(f"  line {n} " + "x" * 70 for n in range(30)))))[1]
        self.assertLessEqual(len(long), push.BODY)
        self.assertTrue(long.startswith("Do you want to proceed?\n"))
        self.assertTrue(long.endswith("❯ 1. Yes\n2. No"), long)
        self.assertEqual(server.app_question(item(screen="Working"))[1], "Working")          # it asks nothing that is known

    def test_what_may_ask_for_trust_only_says_that_it_waits(self):
        two = "\n ❯ 1. {}\n   2. {}"
        for screen, page in ((TRUST, True), (TRUST + "\n\n" + "\n".join(f"status {n}" for n in range(16)), True),
                             ("Do you trust the contents of this directory?" + two.format("Yes, continue", "No, quit"), True),
                             ("Do you trust the files in this folder?" + two.format("Yes, proceed", "No, exit"), True),
                             ("Trust these files?" + two.format("Sure", "Never"), False), ("Is this workspace trusted?", False),
                             ("aws iam create-role --policy file://trust.json\n Do you want to proceed?" + two.format("Yes", "No"), False)):
            self.assertEqual(server.app_question(item(screen=screen)), ("shop waits in Herdr", "It can only go on after an answer in its own terminal, on the computer.")
                             if page else ("shop stopped on a prompt", "Open the office to see it."), screen)
            self.assertEqual(server.asks_trust(item(screen=screen)), page, screen)           # in doubt, only the push is careful
        started = time.time()
        with mock.patch.object(server, "question_title", return_value="Stopped on a prompt"):              # slow by itself on such a text
            self.assertEqual(server.app_question(item(screen="trust " * 30000 + "folder?", viewOnly=True))[1], "Open the office to see it.")
        self.assertLess(time.time() - started, 3)                                           # a hook can bring a text of any length
        self.assertEqual(server.app_question(item(kind="reply", screen="● I trust the files are fine. Merge?"))[0], "shop is waiting for your reply")

    def test_a_question_that_is_over_is_not_sent(self):
        for ends, told in (((), ["An agent"]), (("shop",), ["api stopped on a prompt"]), (("shop", "api"), [])):
            n, both = self.both(), [item(status="open"), item("api", status="open")]
            with mock.patch.object(server.time, "time", return_value=self.at("12:00")):
                for i in both:
                    n.question(i, 1)
            for i in both:
                if i["name"] in ends:
                    i["status"] = "answered"
            n.tick(self.at("12:01"), dict)
            self.assertEqual(n.ntfy, ["An agent is waiting for you. (x2)"])                  # as it was
            self.assertEqual([t[0] for t in n.app.told], ["Agent office"] if not ends else told)

    def test_quiet_hours_and_grouping_are_the_same(self):
        self.notify["quiet"] = ["22:00", "07:00"]
        n = self.both()
        for i in (item(), item("api"), item("docs", screen=TRUST)):
            with mock.patch.object(server.time, "time", return_value=self.at("05:00")):
                n.question(i, 1)
        n.tick(self.at("06:00"), dict)
        self.assertEqual((n.ntfy, n.app.told), ([], []))
        n.tick(self.at("07:01"), dict)
        self.assertEqual(n.ntfy, ["An agent is waiting for you. (x3)"])
        self.assertEqual(n.app.told, [("Agent office", "shop stopped on a prompt.\napi stopped on a prompt.\ndocs stopped on a prompt.", "/#inbox", True)])
        n.tick(self.at("07:30"), dict)
        self.assertEqual((len(n.ntfy), len(n.app.told)), (1, 1))

    def test_the_switch_off_says_nothing_about_the_work(self):
        self.notify["push_detail"] = False
        n = self.both()
        n.tell_app([(item(), "An agent is waiting for you.", "shop stopped on a prompt.")])
        n.tell_app([(item(), "An agent is waiting for you.", "shop"), (None, "An agent has been working.", "shop has")])
        self.assertEqual(n.app.told, [("Agent office", "An agent is waiting for you.", "/#inbox/shop1", True),
                                      ("Agent office", "An agent is waiting for you.\nAn agent has been working.", "/#inbox", True)])

    def test_a_prompt_with_buttons_goes_at_once_to_both(self):
        self.notify.update(actions=True, link="https://o.example")
        n = self.both()
        with mock.patch.object(server.time, "time", return_value=self.at("12:00")):
            n.question(item(), 1)
        self.assertEqual((n.ntfy, [t[2] for t in n.app.told], n.pending, n.moments), (["prompt shop"], ["/#inbox/shop1"], [], []))
        n = self.both(ntfy=False)                                          # without ntfy there are no buttons, and it is grouped as ever
        n.question(item(), 1)
        self.assertEqual((n.ntfy, n.app.told, len(n.moments)), ([], [], 1))


@needs_package
class OverHttpTest(OfficeOverHttp):
    PATHS = ("/api/push", "/api/push/subscribe", "/api/push/remove", "/api/push/test", "/api/push/detail")

    def post(self, path, body):
        status, said = self.call("POST", path, body, token=self.state.token)
        self.said.append(said)
        return json.loads(said)

    def test_token_origin_and_no_secret_anywhere(self):
        self.said, log = [], io.StringIO()
        for path in self.PATHS:
            self.assertEqual(self.call("POST", path, {})[0], 403, path)
            self.assertEqual(self.call("POST", path, {}, token=self.state.token, host="evil.example")[0], 403, path)
        phone, endpoint = Phone(), APPLE + "S3CRET-address"
        with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log), mock.patch.object(push, "RETRY", 0), \
                mock.patch.object(push, "connect", side_effect=OSError("cannot reach " + endpoint)):
            made = self.post("/api/push/subscribe", {"endpoint": endpoint, "keys": phone.keys, "name": "<b>x</b>", "origin": "https://evil.example"})
            self.assertTrue(made["ok"], made)
            device = self.state.push.devices[0]
            self.assertEqual((device["origin"], device["name"]), (f"http://127.0.0.1:{self.port}", "Device"))
            self.assertEqual(self.post("/api/push/subscribe", {"endpoint": "https://evil.example/S3CRET-address", "keys": phone.keys})["ok"], False)
            self.assertEqual(self.post("/api/push/subscribe", {"endpoint": {"a": 1}, "keys": 5})["ok"], False)
            self.assertEqual(self.post("/api/push/test", {"id": made["id"]}), {"ok": False, "error": "The push service could not be reached."})
            with mock.patch.object(push, "connect", side_effect=push.socket.timeout(endpoint)):
                self.assertEqual(self.post("/api/push/test", {"id": made["id"]})["error"], "The push service did not answer in time.")
            self.assertFalse(self.post("/api/push/test", {"id": ["x"]})["ok"])
            with mock.patch.object(self.state.push, "test", side_effect=ValueError(endpoint)):
                self.post("/api/push/test", {"id": made["id"]})
            own = self.post("/api/push", {"endpoint": endpoint})
            self.assertEqual((own["this"]["id"], own["this"]["lastError"], own["others"], own["key"]),
                             (made["id"], "The push service did not answer in time.", [], self.state.push.public))
            other = self.post("/api/push", {"endpoint": APPLE + "else"})
            self.assertEqual((other["this"], [d["id"] for d in other["others"]]), (None, [made["id"]]))
            self.state.cache = None
            self.said.append(self.call("GET", "/api/state")[1])
            self.assertTrue(self.post("/api/push/remove", {"id": made["id"]})["ok"])
        out = b"".join(self.said).decode() + log.getvalue()
        for secret in ("S3CRET", self.state.push.private, phone.keys["auth"], phone.keys["p256dh"]):
            self.assertNotIn(secret, out)
        self.assertNotIn(self.state.push.public, self.said[-2].decode())        # /api/state is read without the token

    def test_the_switch_is_kept_in_config_json(self):
        self.said = []
        self.addCleanup(server.CONFIG["notify"].update, push_detail=True)
        self.state.config_path.write_text(json.dumps({"port": 1, "notify": {"quiet": ["22:00", "07:00"]}}))
        self.assertTrue(self.post("/api/push/detail", {"on": False})["ok"])
        self.assertEqual(json.loads(self.state.config_path.read_text()), {"port": 1, "notify": {"quiet": ["22:00", "07:00"], "push_detail": False}})
        self.assertFalse(self.post("/api/push", {})["detail"])

    def test_the_worker_is_served(self):
        status, text = self.call("GET", "/sw.js")
        self.assertEqual((status, b"notificationclick" in text), (200, True))


class OriginTest(unittest.TestCase):
    def test_the_address_of_the_page(self):
        net = server.Tailnet(True)
        net.host, net.login = "box.tail1234.ts.net", "owner@example.com"
        self.assertEqual(net.origin({"Host": "Box.tail1234.ts.net:8443", "Tailscale-User-Login": "owner@example.com"}), "https://box.tail1234.ts.net:8443")
        self.assertEqual(net.origin({"Host": "127.0.0.1:4477"}), "http://127.0.0.1:4477")


class BadgeTest(unittest.TestCase):
    PAGE = """
        import { createLists } from "./followups.js";
        import { standing } from "./ui/inbox.js";
        const { state, lists: all } = JSON.parse(process.argv[1]);
        const lists = createLists({ post: async () => ({ ok: true }), token: "t",
          fetch: async url => ({ ok: true, json: async () => all[new URL(url, "http://x").searchParams.get("customer")] }) });
        lists.setState(state, "");
        await new Promise(done => setTimeout(done, 200));
        console.log(standing(state, lists, "").n);
        process.exit(0);
    """

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_number_is_the_one_of_the_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = server.State(Path(tmp), data_dir=Path(tmp) / "data", state_dir=Path(tmp) / "state")
            state.herdr, now = False, time.time()
            for cid, folder in (("acme", "acme"), ("globex", "globex"), ("empty", "empty")):
                (state.pm_base / cid).mkdir(parents=True)
                (state.pm_base / cid / "customer.json").write_text(json.dumps({"name": cid, "folders": [str(Path(tmp) / folder)]}))
                if cid == "empty":
                    continue
                with contextlib.closing(store.Store(config.load(cid, state.pm_base))) as s:
                    s.add_run(now, left=0, judge_error="")
                    for n, (part, days, change) in enumerate([("waiting_on_you", 1, {}), ("waiting_on_you", 13, {}), ("waiting_on_you", 15, {}), ("to_do", 1, {}),
                                                              ("waiting_on_you", 1, {"state": "closed"}), ("waiting_on_you", 1, {"state": "done"}),
                                                              ("waiting_on_you", 1, {"state": "snoozed", "until": now + 9e4}),
                                                              ("waiting_on_you", 1, {"state": "snoozed", "until": now - 9})]):
                        record = {"source": "slack", "key": f"m{n}", "thread": f"m{n}", "kind": "message", "author": "Anna", "mine": False,
                                  "ts": now - days * 86400, "link": "", "text": "x", "data": {}}
                        s.put(record)
                        made = s.add_item(part, "x", f"m{n}", [record], by="rule")
                        if change:
                            s.update_item(made, "rule" if change["state"] == "closed" else "me", **change)
            for sid, said in (("a", "Shall I?"), ("b", "All done."), ("c", "Which one?"), ("d", "Shall we?")):
                state.hook({"session_id": sid, "hook_event_name": "UserPromptSubmit", "cwd": "/w/" + sid})
                state.hook({"session_id": sid, "hook_event_name": "Stop", "cwd": "/w/" + sid, "last_assistant_message": said})
            state.get()
            state.dismiss(next(q["id"] for q in state.questions.items if q["address"] == "d"))
            page = {"state": state.get(), "lists": {c["id"]: state.pm_followups(c["id"]) for c in state.get()["customers"]}}
            done = subprocess.run(["node", "--input-type=module", "-e", self.PAGE, json.dumps(page)], cwd=HERE, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.stdout.strip(), str(state.badge()), done.stderr)
            self.assertEqual(state.badge(), 2 + 2 * 3)


class DemoPushTest(unittest.TestCase):
    def test_the_demo_shows_devices_and_sends_nothing(self):
        with mock.patch.dict(server.CONFIG["notify"]), mock.patch.object(push, "connect", side_effect=AssertionError):
            state = server.demo_state()[0]
            do = lambda path, **body: state.push_do("/api/push" + path, body, "http://127.0.0.1:4648")
            first = do("")
            self.assertEqual((first["demo"], first["this"], [d["name"] for d in first["others"]], state.notifier.on()), (True, None, ["iPhone", "Mac"], False))
            self.assertTrue(do("/subscribe", endpoint="demo", keys={}, name="iPhone")["ok"])
            self.assertTrue(do("/test", id="d0")["ok"])
            self.assertEqual(do("")["this"]["name"], "iPhone")
            do("/remove", id="d1")
            self.assertEqual([d["name"] for d in do("")["others"]], ["Mac"])
            self.assertFalse((state.data_dir / "push.json").exists())


if __name__ == "__main__":
    unittest.main()
