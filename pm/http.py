"""The only network code: GET a JSON answer from the server the customer's config names.

No redirect is followed, so a token in a header never reaches another host.
"""
import http.client
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30
FAILURES = {401: "refused the login", 403: "refused access", 429: "is limiting requests"}


class SourceError(Exception):
    """Its text is safe to show on the page. status is the HTTP status, when there was one."""

    def __init__(self, text, status=None):
        super().__init__(text)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None             # urllib then raises HTTPError with the 3xx status


def _url(base, path, params):
    """base + path, when that is https (or http on this computer) and still the host of base."""
    try:
        home, url = urllib.parse.urlsplit(base), urllib.parse.urlsplit(base.rstrip("/") + path)
        safe = home.scheme == "https" or (home.scheme == "http" and home.hostname == "127.0.0.1")
        if not safe or not home.hostname or "@" in home.netloc or home.query or home.fragment \
                or not path.startswith("/") or url.netloc != home.netloc:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise SourceError("has an address that is not allowed: it must be https") from None
    return urllib.parse.urlunsplit(url._replace(query=urllib.parse.urlencode(params)))


def get_json(base: str, path: str, params: dict, headers: dict) -> tuple:
    """(data, response headers). The path is fixed in the caller's code, apart from checked ids."""
    url = _url(base, path, params)
    # The timeout of a socket holds for one read, so a server that trickles could go on for ever. The
    # request therefore runs beside us, and one deadline holds for all of it, headers and body.
    answers = []
    worker = threading.Thread(target=lambda: answers.append(_ask(url, headers)), daemon=True)
    worker.start()
    worker.join(TIMEOUT)
    if not answers:
        raise SourceError("did not answer in time")
    if isinstance(answers[0], SourceError):
        raise answers[0]
    return answers[0]


def _ask(url, headers):
    """(data, response headers), or the SourceError to raise."""
    handlers = [_NoRedirect()]
    if url.startswith("http:"):
        handlers.append(urllib.request.ProxyHandler({}))        # this computer is never reached by a proxy
    # An error is handed back outside its except block: the original can quote a header, and so the token.
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json", **headers}, method="GET")
        with urllib.request.build_opener(*handlers).open(request, timeout=TIMEOUT) as answer:
            return json.loads(answer.read().decode("utf-8")), answer.headers
    except urllib.error.HTTPError as e:
        e.close()
        status = e.code
        if 300 <= status < 400:
            what = "answered with a redirect, which is not followed"
        else:
            what = FAILURES.get(status, "answered with an error")
        failed = SourceError("%s (%d)" % (what, status), status)
    except (OSError, http.client.HTTPException):
        failed = SourceError("could not be reached")
    except Exception:
        failed = SourceError("sent an answer that cannot be read, or the request could not be made")
    return failed
