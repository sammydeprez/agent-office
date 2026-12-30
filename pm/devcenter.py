"""Everything that is sent to Dev Center: finding its addresses, renewing the sign-in, and its reading tools.

The sign-in can write and delete as well: there is no other one. So this file is the only one that has the
access token, TOOLS is all it may be used for, and `_send` is the only place that uses it.
"""
import itertools
import json
import re
import time
import urllib.parse
from collections import namedtuple

from pm import config, http
from pm.http import NotThere, SourceError
from pm.sources import setting

SECRET = config.SECRETS["devcenter"]
CLIENT_NAME = "Agent Office (reads only)"
REDIRECT = "http://127.0.0.1/callback"          # registered without a port: any port then works
SCOPE = "dev-center"
PAUSE = 0.5             # seconds between two calls. The service allows 1500 in 5 minutes, for all programs here together
# tool -> the names of the arguments that may be sent. The service drops a name it does not know without a
# word and then returns everything.
TOOLS = {
    "dev_center_list_work_items": frozenset({"mine", "myAreas", "status", "ids", "sort", "limit", "offset"}),
    "dev_center_list_comments": frozenset({"workItemId"}),
    "dev_center_list_work_item_ask_rounds": frozenset({"workItemId", "state"}),
    "dev_center_list_mention_candidates": frozenset({"workItemId", "q", "limit"})}
GUID = r"[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}"
OPAQUE = re.compile(r"[A-Za-z0-9._~+/=-]{1,1000}")          # a client id, a code or a token
AGENT = {"User-Agent": "agent-office"}
_numbers = itertools.count(1)

Site = namedtuple("Site", "base resource mcp authorize token register")         # the last four are paths on base


def how_to_sign_in(customer_id):
    return "run python3 server.py sign-in %s devcenter in the folder of the office" % customer_id


def _origin(url):
    """The site that `url` names, as it is kept with the sign-in. Asks nobody."""
    base = url.rstrip("/")
    found = urllib.parse.urlsplit(http._url(base, "/", {}))
    if found.path != "/":
        raise SourceError("needs sources.devcenter.url in customer.json to be only https:// and the name of the site")
    return "%s://%s" % (found.scheme, found.netloc.lower())


def discover(url: str) -> Site:
    """The addresses that the service gives, each on the host of `url`. Sends no secret."""
    base = _origin(url)
    resource = http.get_json(base, "/.well-known/oauth-protected-resource/api/mcp", {}, AGENT)[0]
    server = http.get_json(base, "/.well-known/oauth-authorization-server", {}, AGENT)[0]
    for issuer in (server["issuer"], *resource["authorization_servers"]):
        _path(base, issuer)
    if "S256" not in server["code_challenge_methods_supported"]:
        raise SourceError("does not offer the safe way to sign in (S256)")
    return Site(base, resource["resource"], _path(base, resource["resource"]), _path(base, server["authorization_endpoint"]),
                _path(base, server["token_endpoint"]), _path(base, server["registration_endpoint"]))


def _path(base, address):
    """The path of an address that is on the host of base, and nothing but an address."""
    home, found = urllib.parse.urlsplit(base), urllib.parse.urlsplit(address)
    if (found.scheme, found.netloc.lower()) != (home.scheme, home.netloc.lower()) or found.query or found.fragment \
            or not re.fullmatch(r"(/[A-Za-z0-9._~-]+)*/?", found.path):
        raise SourceError("gave an address on another site, which is not used")
    return found.path


def register(site: Site) -> str:
    """A new client id."""
    wanted = {"client_name": CLIENT_NAME, "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"],
              "response_types": ["code"], "token_endpoint_auth_method": "none", "application_type": "native", "scope": SCOPE}
    return _opaque(_post(site, site.register, "application/json", json.dumps(wanted))["client_id"])


def _post(site, path, kind, body):
    return http._request(http._url(site.base, path, {}), {**AGENT, "Content-Type": kind}, body.encode(), http.parse_json, http.TIMEOUT)[0]


def _opaque(value):
    if not isinstance(value, str) or not OPAQUE.fullmatch(value):
        raise ValueError("not a client id or token")
    return value


def _tokens(site, form):
    """(access token, refresh token)"""
    got = _post(site, site.token, "application/x-www-form-urlencoded", urllib.parse.urlencode({**form, "resource": site.resource}))
    return _opaque(got["access_token"]), _opaque(got["refresh_token"])


def _keep(customer, site, client, refresh, sent=False):
    """Saves the sign-in, with the site it is for. sent: this refresh token is on its way to the service, which
    takes it only once."""
    config.save_secret(customer["id"], SECRET, json.dumps(
        {"client_id": client, "refresh_token": refresh, "site": site, **({"sent": True} if sent else {})}))


def redeem(customer: dict, site: Site, client: str, code: str, verifier: str, redirect: str):
    """The end of a sign-in: saves it, and returns a Session."""
    access, refresh = _tokens(site, {"grant_type": "authorization_code", "code": code, "client_id": client,
                                     "redirect_uri": redirect, "code_verifier": verifier})
    _keep(customer, site.base, client, refresh)
    return Session(site, access)


def renew(customer: dict):
    """A Session for one run. The caller has the lock of the run.

    The service takes a refresh token once, and ends the sign-in when it sees one again. So that this one is
    on its way is saved before it is sent: whatever happens then, also to this computer, it is not sent again
    unless the service itself said that it did not use it."""
    again = "needs a new sign-in: " + how_to_sign_in(customer["id"])
    url = setting(customer, "devcenter", "url")
    client, refresh = _kept(customer, _origin(url), again)
    site = discover(url)            # also shows that the service can be reached
    _keep(customer, site.base, client, refresh, sent=True)
    failed = wrong = None
    try:
        access, new = _tokens(site, {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client})
    except SourceError as e:
        failed = SourceError(str(e), e.status)
    except (KeyError, TypeError, ValueError):
        failed = SourceError("sent an answer that cannot be read")
    if failed:
        if failed.status in (400, 401):
            raise SourceError(again)
        # 502 and 504 come from a machine in front of the service: that can have done its work
        if failed.status is None or failed.status < 300 or failed.status in (502, 504):
            raise SourceError("gave no usable answer to the renewal of the sign-in, so that is lost. It " + again)
        _keep(customer, site.base, client, refresh)
        raise failed
    try:
        _keep(customer, site.base, client, new)
    except config.ConfigError as e:
        wrong = str(e)
    if wrong:
        raise SourceError("renewed the sign-in, but the office %s, and the old one is spent. It %s" % (wrong, again))
    return Session(site, access)


def _kept(customer, site, again):
    """(client id, refresh token) from the Keychain, when they are for this site: another one could use them."""
    if config.has_secret(customer["id"], SECRET) is False:
        raise SourceError("is not signed in: " + how_to_sign_in(customer["id"]))
    try:
        kept = json.loads(config.secret(customer["id"], SECRET))
        found = None if kept.get("sent") or kept["site"] != site else (_opaque(kept["client_id"]), _opaque(kept["refresh_token"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        found = None
    if not found:
        raise SourceError(again)
    return found


class Session:
    """The access token, in memory only, and the one way to use it: `call`."""

    def __init__(self, site, access):
        self._site, self._access, self._next = site, access, 0.0

    def call(self, tool: str, arguments: dict) -> dict:
        """What one reading tool returns."""
        params = {"name": tool, "arguments": arguments}
        _check(params)
        time.sleep(max(self._next - time.monotonic(), 0))
        self._next = time.monotonic() + PAUSE
        return _data(self._send(params))

    def _send(self, params):
        """The answer to one message. The only place that uses the token."""
        _check(params)
        number = next(_numbers)
        message = {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": params}
        headers = {**AGENT, "Authorization": "Bearer " + self._access, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        try:
            return http._request(http._url(self._site.base, self._site.mcp, {}), headers, json.dumps(message).encode(),
                                 lambda text: next(m for m in http._messages(text) if m.get("id") == number), http.TIMEOUT)[0]
        except SourceError as e:
            if e.status != 401:
                raise
        raise SourceError("ended the sign-in during the check (401)", 401)


def _check(params):
    """One tool from the list, with arguments from its list."""
    tool, arguments = params["name"], params["arguments"]
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(arguments, dict) or not set(arguments) <= TOOLS[tool]:
        raise SourceError("may not use this tool, or not with these arguments")


def _data(answer):
    """The data in an answer. What an error says is not shown, it can quote anything."""
    result = answer.get("result")
    if not isinstance(result, dict):
        raise SourceError("gave an error")
    said = result.get("structuredContent")
    if said is None and not result.get("isError"):
        try:
            said = json.loads(result["content"][0]["text"])
        except RecursionError:
            raise SourceError("sent an answer that cannot be read") from None
    if result.get("isError"):
        said = said if isinstance(said, dict) else {}
        if said.get("error") == "Work item not found":
            raise NotThere("does not know this item")
        if said.get("status") == 403:
            raise SourceError("does not let this sign-in read it: ask who manages it for access")
        raise SourceError("gave an error")
    if not isinstance(said, dict):
        raise ValueError("no data")
    return said
