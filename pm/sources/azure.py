"""Azure DevOps: the active pull requests I created or must review, and their comment threads: what others
wrote in threads that are not resolved, and everything I wrote.

There is no key in the Keychain: each run asks the Azure command line (`az`) for a short-lived token, which
stays in memory.
"""
import re
import subprocess
import urllib.parse

from pm.http import SourceError, WebPage, get_json
from pm.sources import my_id, reading, setting, stamp

RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"        # Azure DevOps, the same for every organisation
AZ_LIMIT = 60           # seconds
PAGE = 100
NOT_SIGNED_IN = "is not signed in: run az login in a terminal"
STATES = {"active": "opened", "completed": "merged", "abandoned": "closed"}         # as rules.py knows them
OPEN, RESOLVED = ("active", "pending"), ("fixed", "closed", "wontFix", "byDesign")
# "<repository>!<number>", with "<project>/" in front when no project is set; names can have spaces and dots
KEY = re.compile(r"(?:(?!\.\.?/)([^/\\]+)/)?(?!\.\.?!)([^/\\]+)!([0-9]{1,10})")
MENTION = re.compile(r"@<([0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12})>")
TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)")
TENANT = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*")


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("Azure DevOps"):
        azure = _Azure(customer)
        azure.check_login()
        found, numbers, moved = {}, {}, []
        for who in ("creatorId", "reviewerId"):
            for pr in azure.pull_requests(who):
                found[azure.key(pr)] = pr
                numbers[pr["pullRequestId"]] = azure.key(pr)
        for key in known:
            if not KEY.fullmatch(key) or key in found:
                continue
            number = int(KEY.fullmatch(key).group(3))
            if number not in numbers:
                pr = azure.pull_request(number)     # it left the queries: read it for its final state
                if not pr:
                    continue
                numbers[number] = azure.key(pr)
                found[numbers[number]] = pr
            if numbers[number] != key:              # its repository or project has another name by now
                moved.append(azure.left_behind(key, now))
        records = moved
        for key, pr in found.items():
            records += azure.records(key, pr)
        return records, str(now), {}


def _time(text):
    """A time of Azure DevOps: up to seven digits after the point, or none."""
    whole, fraction, zone = TIME.fullmatch(text).groups()
    return stamp("%s.%s%s" % (whole, (fraction or "0")[:6], zone))


def _part(name):
    """A name as one part of a path."""
    if not isinstance(name, str) or name in ("", ".", ".."):
        raise ValueError("not a name")
    return urllib.parse.quote(name, safe="")


def _token(tenant):
    """A token for Azure DevOps from the Azure command line. Nothing az prints is ever quoted: it can hold one."""
    command = ["az", "account", "get-access-token", "--resource", RESOURCE, "--query", "accessToken", "--output", "tsv"]
    done, wrong = None, ""
    try:
        done = subprocess.run(command + (["--tenant", tenant] if tenant else []), stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=AZ_LIMIT)
    except subprocess.TimeoutExpired:
        wrong = "got no token: the Azure command line (az) took too long"
    except OSError:
        wrong = "needs the Azure command line, and az was not found: install it, then run az login"
    if wrong:           # raised here, so that the error does not carry the command's output
        raise SourceError(wrong)
    token = done.stdout.strip()
    if done.returncode or not re.fullmatch(r"[!-~]+", token):
        raise SourceError(NOT_SIGNED_IN)
    return token


class _Azure:
    def __init__(self, customer):
        settings = customer["sources"].get("azure") or {}
        self.url = setting(customer, "azure", "url").rstrip("/")
        self.me = my_id(customer, "azure").lower()
        self.project = setting(customer, "azure", "project") if "project" in settings else ""
        if self.project in (".", ".."):
            raise SourceError("needs sources.azure.project in customer.json to be the name of a project")
        tenant = setting(customer, "azure", "tenant") if "tenant" in settings else ""
        if tenant and not TENANT.fullmatch(tenant):
            raise SourceError("needs sources.azure.tenant in customer.json to be a tenant id or domain")
        skip = settings.get("skip_users", [])
        if not isinstance(skip, list):
            raise SourceError("needs sources.azure.skip_users in customer.json: it must be a list")
        self.skip = {str(uid).lower() for uid in skip}
        self.headers = {"Authorization": "Bearer " + _token(tenant)}

    def get(self, path, params):
        """A sign-in can be asked for with a 401, a redirect, or a web page."""
        try:
            return get_json(self.url, path, params, self.headers)[0]
        except WebPage:
            pass
        except SourceError as e:
            if not (e.status == 401 or e.status and 300 <= e.status < 400):
                raise
        raise SourceError(NOT_SIGNED_IN)

    def check_login(self):
        user = self.get("/_apis/connectionData", {}).get("authenticatedUser")
        if not self.mine(user):
            raise SourceError("did not find me.azure of customer.json in the login of az: is az login the right account?")

    def mine(self, person):
        return str((person or {}).get("id")).lower() == self.me

    def pull_requests(self, who):
        """All active pull requests with me as creator or as reviewer. No page says whether another follows."""
        path = ("/" + _part(self.project) if self.project else "") + "/_apis/git/pullrequests"
        found, seen = [], set()
        while True:
            page = self.get(path, {"searchCriteria." + who: self.me, "searchCriteria.status": "active",
                                   "$top": PAGE, "$skip": len(found), "api-version": "7.1"})["value"]
            numbers = {pr["pullRequestId"] for pr in page}
            if numbers and numbers <= seen:
                raise SourceError("gave the same page twice")
            seen |= numbers
            found += page
            if len(page) < PAGE:
                return found

    def pull_request(self, number):
        """One pull request, also a finished one, or None when it no longer exists."""
        try:
            return self.get("/_apis/git/pullrequests/%d" % number, {"api-version": "7.1"})
        except SourceError as e:
            if e.status == 404:
                return None
            raise

    def key(self, pr):
        repository = pr["repository"]
        key = "%s!%d" % (repository["name"], pr["pullRequestId"])
        if not self.project:
            key = "%s/%s" % (repository["project"]["name"], key)
        if not KEY.fullmatch(key):
            raise ValueError("not a pull request")
        return key

    def link(self, project, repository, number):
        return "%s/%s/_git/%s/pullrequest/%d" % (self.url, _part(project), _part(repository), int(number))

    def left_behind(self, key, now):
        """A renamed pull request under its old key: closed there, so that its items close."""
        project, repository, number = KEY.fullmatch(key).groups()
        return {"source": "azure", "key": key, "thread": key, "kind": "mr", "author": "", "mine": False, "ts": now,
                "link": self.link(project or self.project, repository, number) if project or self.project else "", "text": "",
                "data": {"state": "closed", "mine": False, "reviewer_me": False, "has_reviewer": False,
                         "open_notes_for_me": False, "review_asked_at": None}}

    def reset_at(self, threads):
        """When my vote was last given or taken away: what I wrote before that answers no new request. None
        when I never voted."""
        voted, reset = [], []
        for thread in threads:
            what = ((thread.get("properties") or {}).get("CodeReviewThreadType") or {}).get("$value")
            for comment in thread.get("comments") or []:
                if what == "VoteUpdate" and self.mine(comment.get("author")):
                    voted.append(_time(comment["publishedDate"]))
                elif what == "ResetMultipleVotes":
                    reset.append(_time(comment["publishedDate"]))
        return max(voted + [t for t in reset if t > min(voted)]) if voted else None

    def records(self, key, pr):
        """The pull request, what others wrote in its open threads, and all I wrote."""
        repository, number = pr["repository"], pr["pullRequestId"]
        project, state = repository["project"]["name"], STATES[pr["status"]]
        link = self.link(project, repository["name"], number)
        threads = []
        if state == "opened":
            threads = self.get("/%s/_apis/git/repositories/%s/pullRequests/%d/threads"
                               % (_part(project), _part(repository["id"]), number), {"api-version": "7.1"})["value"]
        author, reviewers = pr["createdBy"], pr.get("reviewers") or []
        mine = self.mine(author)
        # a mention is @<id>: the names that this pull request knows
        names = {str(p.get("id")).lower(): p.get("displayName") for p in
                 [author, *reviewers, *(c.get("author") or {} for t in threads for c in t.get("comments") or [])]}
        names[self.me] = "you"

        def readable(text):
            return MENTION.sub(lambda m: "@" + (names.get(m.group(1).lower()) or "someone"), text or "")

        messages, others, unanswered, still_open = [], [], False, []
        for thread in threads:
            if thread.get("isDeleted"):
                continue
            talk = str(int(thread["id"]))
            comments = [c for c in thread.get("comments") or [] if c.get("commentType") != "system"
                        and not c.get("isDeleted") and str((c.get("author") or {}).get("id")).lower() not in self.skip]
            status = thread.get("status")
            others += [_time(c["publishedDate"]) for c in comments if not self.mine(c["author"])]
            unanswered = unanswered or bool(status in OPEN and comments and not self.mine(comments[-1]["author"]))
            # what I wrote in a resolved one is an answer, but asks nothing any more
            kind = "reply" if status in RESOLVED else "message"
            if comments and kind == "message":      # also one without a status: nobody says it is finished
                still_open.append(talk)
            for comment in comments:
                if kind == "reply" and not self.mine(comment["author"]):
                    continue
                messages.append({
                    "source": "azure", "key": "%s/note/%s.%d" % (key, talk, int(comment["id"])), "thread": key,
                    "kind": kind, "author": comment["author"].get("displayName") or "",
                    "mine": self.mine(comment["author"]), "ts": _time(comment["publishedDate"]),
                    "link": "%s?discussionId=%s" % (link, talk), "text": readable(comment.get("content")),
                    "data": {"discussion": talk}})
        # a group is never me; someone who declined gives no vote any more
        me = next((r for r in reviewers if self.mine(r) and not r.get("isContainer")), None)
        asked = bool(me) and not me.get("hasDeclined") and me.get("vote") == 0 and not pr.get("isDraft")
        theirs = [r for r in reviewers if not self.mine(r) and (r.get("vote") or not r.get("hasDeclined"))]
        votes = [r.get("vote") or 0 for r in theirs]
        asked_at = self.reset_at(threads) if asked and not mine else None
        others += [asked_at] if asked_at else []
        record = {"source": "azure", "key": key, "thread": key, "kind": "mr",
                  "author": author.get("displayName") or "", "mine": mine,
                  "ts": max(others) if others else _time(pr["creationDate"]), "link": link, "text": pr["title"],
                  "data": {"state": state, "created": _time(pr["creationDate"]), "mine": mine,
                           "has_reviewer": bool(theirs), "reviewer_me": asked,
                           "my_vote": me.get("vote") if me else None,
                           "approved": bool(votes) and all(v > 0 for v in votes),
                           "vote_against": min(votes + [0]),
                           "open_notes_for_me": mine and unanswered, "review_asked_at": asked_at,
                           **({"open_discussions": sorted(still_open)} if state == "opened" else {})}}
        return [record] + messages
