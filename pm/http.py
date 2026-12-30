"""The network code: GET a JSON answer from the server the customer's config names, and run one
reading tool of Slack through Composio. pm/devcenter.py sends its messages through `_request` too.

No redirect is followed, so a token in a header never reaches another host.
"""
import http.client
import itertools
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30
DEEP, CUT = 200, "nested too deeply"        # levels of JSON that are kept, and the key of what replaces the rest
FAILURES = {401: "refused the login", 403: "refused access", 429: "is limiting requests"}

COMPOSIO = "https://connect.composio.dev"
COMPOSIO_TIMEOUT = 90
EXECUTE = "COMPOSIO_MULTI_EXECUTE_TOOL"
# The key opens every app that is connected in Composio, for writing too. This list is the only limit.
ALLOWED_TOOLS = frozenset({
    "SLACK_SEARCH_MESSAGES", "SLACK_LIST_CONVERSATIONS",
    "SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION", "SLACK_RETRIEVE_DETAILED_USER_INFORMATION"})
# the errors of Slack that may be named on the page
KNOWN = re.compile(r"\b(invalid_auth|not_authed|account_inactive|token_revoked|token_expired|missing_scope|"
                   r"no_permission|channel_not_found|invalid_arguments|invalid_cursor|internal_error)\b")
_sessions = {}          # (address, key) -> the id of the open MCP session, None when the server gives none
_numbers = itertools.count(1)


class SourceError(Exception):
    """Its text is safe to show on the page. status is the HTTP status, when there was one. position: what the
    source learned although it returns nothing; the next run gets it."""

    def __init__(self, text, status=None, position=None):
        super().__init__(text)
        self.status, self.position = status, position


class NoAnswer(SourceError):
    """A timeout, a connection that failed or a server that is not there: it can work the next time."""


class WebPage(SourceError):
    """A web page where data was asked, or status 203: that is how a sign-in page arrives."""


class NotThere(SourceError):
    """Slack does not know this user or thread."""


class AnswerTooBig(Exception):
    """Composio sent only a preview of the answer; ask for a smaller page."""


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


def get_json(base: str, path: str, params: dict, headers: dict, sign_in: bool = False) -> tuple:
    """(data, response headers). The path is fixed in the caller's code, apart from checked ids.
    sign_in: a 203 or a web page is a WebPage error."""
    return _request(_url(base, path, params), headers, None, parse_json, TIMEOUT, sign_in)


def parse_json(text):
    """json.loads, but one part that is nested too deeply does not cost the whole answer: Python 3.9 gives up
    at about 1,000 levels. Every object below DEEP levels then becomes {CUT: true}."""
    try:
        return json.loads(text)
    except RecursionError:
        pass
    kept, depth, cut, done = [], 0, 0, 0         # cut: the depth where the cut started, 0 outside one
    for found in re.finditer(r'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{}]', text):
        what = found.group()
        if what in ("{", "["):
            depth += 1
            if what == "{" and depth > DEEP and not cut:
                cut = depth
                kept += [text[done:found.start()], json.dumps({CUT: True})]
        elif what in ("}", "]"):
            if depth == cut:
                cut, done = 0, found.end()
            depth -= 1
    return json.loads("".join(kept) + text[done:])


def _request(url, headers, body, parse, timeout, sign_in=False):
    """(what parse makes of the answer, response headers). A GET, or a POST when there is a body."""
    # The timeout of a socket holds for one read, so a server that trickles could go on for ever. The
    # request therefore runs beside us, and one deadline holds for all of it, headers and body.
    answers = []
    worker = threading.Thread(target=lambda: answers.append(_ask(url, headers, body, parse, timeout, sign_in)), daemon=True)
    worker.start()
    worker.join(timeout)
    if not answers:
        raise NoAnswer("did not answer in time")
    if isinstance(answers[0], SourceError):
        raise answers[0]
    return answers[0]


def _ask(url, headers, body, parse, timeout, sign_in):
    """What _request returns, or the SourceError to raise."""
    handlers = [_NoRedirect()]
    if url.startswith("http:"):
        handlers.append(urllib.request.ProxyHandler({}))        # this computer is never reached by a proxy
    # An error is handed back outside its except block: the original can quote a header, and so the token.
    try:
        request = urllib.request.Request(url, body, {"Accept": "application/json", **headers},
                                         method="GET" if body is None else "POST")
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as answer:
            status, text = answer.status, answer.read().decode("utf-8")
            if not (sign_in and (status == 203 or text.lstrip().startswith("<"))):
                return parse(text), answer.headers
        failed = WebPage("answered with a web page", status)
    except urllib.error.HTTPError as e:
        e.close()
        status = e.code
        if 300 <= status < 400:
            what = "answered with a redirect, which is not followed"
        else:
            what = FAILURES.get(status, "answered with an error")
        failed = (NoAnswer if status in (502, 503, 504) else SourceError)("%s (%d)" % (what, status), status)
    except (OSError, http.client.HTTPException):
        failed = NoAnswer("could not be reached")
    except Exception:
        failed = SourceError("sent an answer that cannot be read, or the request could not be made")
    return failed


def composio(tool: str, arguments: dict, account: str, key: str) -> dict:
    """The data that one reading tool of Slack returns for this account. Without an account Composio would
    take one itself, and that can be the Slack of another customer."""
    if not isinstance(account, str) or not account.strip():
        raise SourceError("needs the Composio account of this customer")
    params = {"name": EXECUTE, "arguments": {
        "sync_response_to_workbench": False,
        "tools": [{"tool_slug": tool, "account": account, "arguments": arguments}]}}
    _check(params)              # before a session is opened
    session = (COMPOSIO, key)
    for again in (False, True):
        try:
            if again or session not in _sessions:
                _sessions[session] = _open(key)
            answer = _rpc("tools/call", params, key, _sessions[session])[0]
            break
        except SourceError as e:
            if e.status == 404 and not again:       # the session has ended
                continue
            failed = type(e)("is read through Composio, which %s" % e, e.status)
        raise failed
    return _data(answer)


def _check(params):
    """Exactly one tool, and one from the list."""
    tools = params["arguments"]["tools"]
    if params["name"] != EXECUTE or len(tools) != 1 or not isinstance(tools[0]["tool_slug"], str) \
            or tools[0]["tool_slug"] not in ALLOWED_TOOLS:
        raise SourceError("may not use this tool")


def _open(key):
    """A new MCP session: its id."""
    session = _rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "agent-office", "version": "1"}}, key, None)[1]
    _rpc("notifications/initialized", None, key, session)
    return session


def _rpc(method, params, key, session):
    """(the answer, the session id) of one message to Composio's MCP server. The only place that sends one."""
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message.update(id=next(_numbers), params=params)
    if method == "tools/call":
        _check(params)
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "User-Agent": "agent-office", "x-consumer-api-key": key}
    if session:
        headers["Mcp-Session-Id"] = session

    def parse(text):
        if params is None:
            return None             # a notification has no answer
        return next(m for m in _messages(text) if m.get("id") == message["id"])
    answer, got = _request(_url(COMPOSIO, "/mcp", {}), headers, json.dumps(message).encode(), parse, COMPOSIO_TIMEOUT)
    return answer, got.get("Mcp-Session-Id") or session


def _messages(text):
    """The JSON messages in an answer, which is one message or an event stream."""
    if text.lstrip().startswith("{"):
        return [json.loads(text)]
    # not splitlines: that also cuts at characters that can be in the text of a message
    events = [[line[5:] for line in re.split(r"\r\n|\n|\r", event) if line.startswith("data:")]
              for event in re.split(r"(?:\r\n|\n|\r){2}", text)]
    return [json.loads("\n".join(lines)) for lines in events if "".join(lines).strip()]


def _data(answer):
    """The data in an answer to tools/call. Raises when there is none, or only a preview of it."""
    errors, response = [answer.get("error")], {}
    try:
        if "result" in answer:
            said = json.loads(answer["result"]["content"][0]["text"])
            result, = (said.get("data") or {}).get("results") or [{}]
            response = result.get("response") or {}
            errors += [response.get("error"), result.get("error"), said.get("error")]
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        response = {}
    data = response.get("data")
    if response.get("successful") is True:
        if data is None and "data_preview" in response:
            raise AnswerTooBig()
        if isinstance(data, dict) and data.get("ok") is not False:
            return data
    if isinstance(data, dict):
        errors.append(data.get("error"))
    error = " ".join(str(e) for e in errors if e)           # it can quote anything, so it is not shown
    if re.search(r"rate.?limit", error, re.I):
        raise SourceError("is limiting requests", 429)
    if re.search(r"\b(users?_not_found|user_not_visible|thread_not_found|message_not_found)\b", error):
        raise NotThere("does not know this user or thread")
    known = KNOWN.search(error)
    raise SourceError("gave an error through Composio" + (": " + known.group() if known else ""))
