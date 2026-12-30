"""The one-time sign-in to Dev Center, in a terminal: python3 server.py sign-in <customer> devcenter

What comes back from the browser is kept in the Keychain. No code, state or token is printed, also not in an
error, and the address that is printed is one on this computer that leads to the sign-in page.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pm import config, devcenter
from pm.http import SourceError
from pm.sources import reading, setting

WAIT = 20 * 60          # seconds; the service does not wait longer either
EXPLAIN = """Sign in to Dev Center for %s

Your browser opens the sign-in page of %s. Read this first:

- The page approves everything at once: reading, and also writing and deleting, in every product it lists.
  There is no approval for reading only.
- The office uses it only to read: work items, their comments and their open questions. It cannot call
  anything else (TOOLS in pm/devcenter.py).
- The page calls this program "%s".
- You can withdraw it on the Dev Center site at any time: open your profile, then Connected assistants.
"""
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Agent office</title><style>body{font:18px/1.5 system-ui;max-width:32em;margin:20vh auto;padding:0 1em}</style>
<script>history.replaceState(null, "", "/")</script><p>%s</p></html>"""         # the address had the code in it
CLOSE = "You can close this page and go back to the terminal: it says whether it worked."
NOT_IT = "This is not the answer the office waits for."


def sign_in(customer_id, base, write, ask=input, say=print, browse=None, wait=WAIT) -> None:
    """Raises SourceError or ConfigError with what went wrong. write(path, change): see write_config of the server."""
    customer = config.load(customer_id, base)
    with reading("Dev Center"):
        url = setting(customer, "devcenter", "url")
    say(EXPLAIN % (customer["name"], url, devcenter.CLIENT_NAME))
    ask("Press Enter to go on, or Ctrl-C to stop. ")
    lock = busy = None
    try:
        lock = config.lock(customer)        # a check that renews the old sign-in meanwhile would save that over the new one
    except BlockingIOError:
        busy = True
    if busy:
        raise SourceError("A check of this customer is going on. Try again when it is done.")
    try:
        with reading("Dev Center"):
            session = _approve(customer, url, say, browse, wait)
    finally:
        os.close(lock)
    say("Signed in. It is kept in the Keychain as agent-office-%s-%s." % (customer_id, devcenter.SECRET))
    if customer["me"].get("devcenter"):
        say("Your id is already in customer.json. Press Refresh in the Inbox to read Dev Center.")
        return
    mine = _my_id(session, ask, say)
    if mine:
        ok, wrong = write((customer["dir"] / "customer.json").resolve(), lambda data: data.setdefault("me", {}).update(devcenter=mine))
        if ok:
            say("Your id is now in customer.json. Press Refresh in the Inbox to read Dev Center.")
            return
        say("Your id could not be saved in customer.json: %s" % wrong)
    say('You stay signed in, but nothing is read without your id. Run this again with another address, or put it in\n'
        '%s yourself: "me": { "devcenter": "<your person GUID in Dev Center>" }.\n'
        'Who manages Dev Center can tell you that GUID.' % (customer["dir"] / "customer.json"))


def _approve(customer, url, say, browse, wait):
    """The page in the browser, and what comes back: a Session."""
    site = devcenter.discover(url)
    client = devcenter.register(site)
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    listener = _Listener(state)
    try:
        listener.target = site.base + site.authorize + "?" + urllib.parse.urlencode({
            "client_id": client, "redirect_uri": listener.redirect, "response_type": "code", "scope": devcenter.SCOPE,
            "resource": site.resource, "code_challenge": challenge, "code_challenge_method": "S256", "state": state})
        say("Waiting for your approval, at most %d minutes. If no browser opens, open this on this computer:\n%s" % (
            WAIT // 60, listener.start))
        if browse is None:
            import webbrowser
            browse = webbrowser.open
        try:
            browse(listener.start)
        except Exception:
            pass                    # no browser: the address is on the screen
        code = listener.answer(wait)
    finally:
        listener.close()
    return devcenter.redeem(customer, site, client, code, verifier, listener.redirect)


class _Listener:
    """A web server on this computer for one answer of the browser."""

    def __init__(self, state):
        self.target, self.state, self.code, self.wrong = "", state, "", ""
        self.lock, self.came, self.taken = threading.Lock(), threading.Event(), False
        listener, first = self, "/" + secrets.token_urlsafe(12)

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                if self.headers.get("Host") != listener.host:
                    self.say(400, NOT_IT)
                elif url.path == first:
                    self.say(302, "", {"Location": listener.target})
                elif url.path != "/callback":
                    self.say(404, NOT_IT)
                elif not listener.take(url.query):
                    self.say(400, NOT_IT)
                else:
                    try:
                        self.say(200, CLOSE)
                    finally:
                        listener.came.set()

            def say(self, status, text, headers=()):
                body = (PAGE % text).encode()
                self.send_response(status)
                for name, value in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body)),
                                    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", **dict(headers)}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass                    # the address of an answer has the code in it

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *args):
                pass                    # a browser that went away; the traceback could hold an address

        self.server = Server(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:%d" % self.server.server_address[1]
        self.start, self.redirect = "http://%s%s" % (self.host, first), "http://%s/callback" % self.host
        threading.Thread(target=self.server.serve_forever, args=(0.1,), daemon=True).start()

    def take(self, query):
        """Whether this is the answer: the first one with the right state."""
        got = urllib.parse.parse_qs(query, keep_blank_values=True)
        state = got.get("state", [])
        if len(state) != 1 or not hmac.compare_digest(state[0].encode("utf-8", "replace"), self.state.encode()):
            return False
        with self.lock:
            if self.taken:
                return False
            self.taken = True
        code = got.get("code", [])
        if "error" in got:
            self.wrong = "was not approved"
        elif len(code) != 1 or not re.fullmatch(devcenter.OPAQUE, code[0]):
            self.wrong = "sent an answer without a code"
        else:
            self.code = code[0]
        return True

    def answer(self, wait):
        if not self.came.wait(wait):
            raise SourceError("got no approval in time. Nothing was saved: run the command again")
        if self.wrong:
            raise SourceError(self.wrong + ". Nothing was saved: run the command again")
        return self.code

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _my_id(session, ask, say):
    """The person GUID that belongs to his address, or ""."""
    email = ask("Your work email address, to find your own items: ").strip().lower()
    found = set()
    if email:
        with reading("Dev Center"):
            # the service only looks for people beside an item; any item will do
            items = session.call("dev_center_list_work_items", {"limit": 1})["items"]
            if items:
                got = session.call("dev_center_list_mention_candidates", {"workItemId": items[0]["workItemId"], "q": email, "limit": 25})
                found = {str(p["personGuid"]) for p in got["items"] if (p["email"] or "").strip().lower() == email}
    if len(found) == 1:
        return found.pop()
    say("Nobody with exactly that address was found." if email else "No address was given.")
    return ""
