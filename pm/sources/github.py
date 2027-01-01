"""GitHub: the open pull requests I wrote or must review, with their reviews and comments, and the issues
that are mine.

Everything goes by GraphQL: only there is it known whether a review thread is resolved. The address is
fixed, the texts of the queries are the constants below, and none of them writes.
"""
import json
import re
from datetime import datetime, timezone

from pm import config
from pm.http import TIMEOUT, SourceError, _request, _url, parse_json
from pm.sources import FIRST, mention, my_id, new_since, reading, setting

API = "https://api.github.com"
SITE = "https://github.com/"
OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}")
# "<owner>/<repo>#<number>": pull requests and issues of a repository share their numbers
KEY = re.compile(r"([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})#([1-9][0-9]{0,9})")
STATES = {"OPEN": "opened", "MERGED": "merged", "CLOSED": "closed"}          # as rules.py knows them
WHOLE = ("pullRequests", "issues", "reviewThreads", "comments")     # a hole in one of these is not "nothing"
VERDICTS = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")        # a review with a comment only changes none of them
TALK = "conversation"       # the discussion of all that is not in a review thread; it is never resolved


def _list(field, what, first, more=""):
    """The first page of a connection, and how to go on."""
    return "%s(first: %d%s) { pageInfo { hasNextPage endCursor } nodes { %s } }" % (field, first, more, what)


AUTHOR = "author { __typename login }"
REQUEST = "requestedReviewer { __typename ... on User { login } }"
NOTE = "id body createdAt publishedAt updatedAt state url " + AUTHOR         # of a review thread
EVENTS = ", itemTypes: [REVIEW_REQUESTED_EVENT, READY_FOR_REVIEW_EVENT]"
# (type, field): what is asked of each entry, how many at once, and arguments beside that. The sizes keep
# every query far below the 500,000 nodes that GitHub allows
NESTED = {
    ("PullRequest", "reviewRequests"): (REQUEST, 20, ""),
    ("PullRequest", "reviews"): ("id state body submittedAt updatedAt url " + AUTHOR, 50, ""),
    ("PullRequest", "comments"): ("id body createdAt updatedAt url " + AUTHOR, 50, ""),
    ("PullRequest", "reviewThreads"): ("id isResolved " + _list("comments", NOTE, 20), 30, ""),
    ("PullRequest", "timelineItems"): (
        "__typename ... on ReviewRequestedEvent { createdAt %s } ... on ReadyForReviewEvent { createdAt }" % REQUEST,
        50, EVENTS),
    ("PullRequestReviewThread", "comments"): (NOTE, 50, ""),
    ("Issue", "assignees"): ("login", 10, ""),
    ("Issue", "comments"): ("id body createdAt updatedAt url " + AUTHOR, 30, ""),
}


def _nested(kind):
    return " ".join(_list(field, what, first, more) for (of, field), (what, first, more) in NESTED.items() if of == kind)


PULL = "__typename id number title state isDraft url createdAt %s %s" % (AUTHOR, _nested("PullRequest"))
# another name for the state: one query may not have two fields "state" of different types
ISSUE = "__typename id number title issueState: state url createdAt updatedAt %s %s" % (AUTHOR, _nested("Issue"))
REPOSITORY = "repository(owner: $owner, name: $name)"
# every text that is ever sent
QUERIES = {
    "viewer": "query { viewer { login } }",
    "pulls": "query($owner: String!, $name: String!, $after: String) { %s { %s } }" % (REPOSITORY, _list(
        "pullRequests", "id number author { login } " + _list("reviewRequests", REQUEST, 10), 50,
        ", after: $after, states: [OPEN]")),
    "issues": "query($owner: String!, $name: String!, $after: String, $filter: IssueFilters!) { %s { %s } }" % (
        REPOSITORY, _list("issues", ISSUE, 25, ", after: $after, filterBy: $filter")),
    "one": "query($owner: String!, $name: String!, $number: Int!) { %s { nameWithOwner issueOrPullRequest"
           "(number: $number) { ... on PullRequest { %s repository { nameWithOwner } } "
           "... on Issue { %s repository { nameWithOwner } } } } }" % (REPOSITORY, PULL, ISSUE),
    **{"%s.%s" % (kind, field): "query($id: ID!, $after: String) { node(id: $id) { ... on %s { %s } } }"
       % (kind, _list(field, what, first, ", after: $after" + more))
       for (kind, field), (what, first, more) in NESTED.items()},
}


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("GitHub"):
        github = _GitHub(customer)
        github.check_login()
        names = {repo: "%s/%s" % (github.owner, repo) for repo in github.repos}
        since = {repo: _since(position, name, now) for repo, name in names.items()}
        issues, wanted = {}, {}     # key -> the issue as read; key -> (repository, number) to read on its own
        for repo in github.repos:
            for pr in github.open_pulls(repo):
                key = github.key(repo, pr["number"])
                if key in known or github.mine(pr["author"]) or github.requested(pr["reviewRequests"]):
                    wanted[key] = repo, pr["number"]
            for wish in ({"states": ["OPEN"], "assignee": github.login}, {"states": ["OPEN"], "createdBy": github.login},
                         {"mentioned": github.login, "since": _iso(since[repo])}):
                for issue in github.issues(repo, wish):
                    issues[github.key(repo, issue["number"])] = issue
        records = []
        for key in known:       # it left the queries: read it once more by its number
            found = KEY.fullmatch(key)
            if not found:
                continue
            if found.group(1) != github.owner or found.group(2) not in github.repos:
                records.append(_gone(key))      # renamed, removed or written otherwise: not followed under this key
            elif key not in issues:
                wanted[key] = found.group(2), int(found.group(3))
        for key, (repo, number) in wanted.items():
            thing = github.one(repo, number)
            if not thing:
                records.append(_gone(key))
            elif thing["__typename"] == "PullRequest":
                records += github.pull_request(key, repo, thing, since[repo])
            else:
                issues[key] = thing
        for key, issue in issues.items():
            records += github.issue(key, issue["repo"], issue, since[issue["repo"]])
        return records, json.dumps({name.lower(): [name, now] for name in names.values()}), {}


def _since(position, name, now):
    """From when on the repository `name` is read. The position is JSON of {"<owner>/<repo>" in lower case:
    [as it was written, time of that run]}. A repository without a time (new, renamed, put back), one that is
    written otherwise now, so that its items have other keys, and every one when the position cannot be read,
    is read as in a first run."""
    try:
        written, at = json.loads(position)[name.lower()]
        return new_since(at if written == name else "", now)
    except (ValueError, KeyError, TypeError):
        return now - FIRST


def _time(text):
    return datetime.strptime(re.sub(r"\.\d+", "", text), "%Y-%m-%dT%H:%M:%S%z").timestamp()


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _login(person):
    """The login in lower case, or "" for an account that was deleted."""
    return ((person or {}).get("login") or "").lower()


def _hidden(error, data):
    """Whether this error only says that the token may not see who was asked to review, and nothing is there."""
    path = error.get("path")
    if error.get("type") != "FORBIDDEN" or not isinstance(path, list) or path[-1:] != ["requestedReviewer"]:
        return False
    try:
        for step in path:
            data = data[step]
    except (KeyError, IndexError, TypeError):
        return False
    return data is None


def _gone(key):
    """A pull request or issue that is not there under this key any more, see rules.gone."""
    return {"source": "github", "key": key, "thread": key, "kind": "gone"}


class _GitHub:
    def __init__(self, customer):
        settings = customer["sources"].get("github") or {}
        self.owner = setting(customer, "github", "owner")
        if not OWNER.fullmatch(self.owner):
            raise SourceError("needs sources.github.owner in customer.json to be the name of an organisation or user")
        repos = settings.get("repos")
        if not isinstance(repos, list) or not repos or not all(
                isinstance(r, str) and REPO.fullmatch(r) and r not in (".", "..") for r in repos):
            raise SourceError("needs sources.github.repos in customer.json: a list of names of repositories, not empty")
        self.repos = list({r.lower(): r for r in reversed(repos)}.values())[::-1]      # GitHub knows no case
        skip = settings.get("skip_users", [])
        if not isinstance(skip, list):
            raise SourceError("needs sources.github.skip_users in customer.json: it must be a list")
        self.skip = {str(login).lower() for login in skip}
        self.login = my_id(customer, "github")
        self.me = self.login.lower()
        self.my_name = mention(self.login, re.I)
        self.entry = "agent-office-%s-%s" % (customer["id"], config.SECRETS["github"])
        self.headers = {"Authorization": "Bearer " + config.secret(customer["id"], config.SECRETS["github"]),
                        "Content-Type": "application/json", "User-Agent": "agent-office"}

    # --- asking

    def send(self, name, variables, repo=""):
        """The "data" of one query of QUERIES. The only place that sends. Error texts of GitHub are never shown."""
        body = json.dumps({"query": QUERIES[name], "variables": variables}).encode()
        try:
            answer = _request(_url(API, "/graphql", {}), self.headers, body, parse_json, TIMEOUT)[0]
        except SourceError as e:
            if e.status == 401:
                raise SourceError("refused the token, or it has expired (401): make a new one and store it as "
                                  + self.entry, 401) from None
            if e.status in (403, 429):      # the secondary limit
                raise SourceError("is limiting requests", e.status) from None
            raise
        data, errors = answer.get("data"), answer.get("errors") or []
        kinds = {e.get("type") for e in errors}
        if kinds & {"RATE_LIMITED", "RATE_LIMIT"} or any("rate limit" in str(e.get("message")).lower() for e in errors):
            raise SourceError("is limiting requests")
        errors = [e for e in errors if not _hidden(e, data)]
        kinds = {e.get("type") for e in errors}
        where = "%s/%s" % (self.owner, repo)
        cannot = ("cannot read %s: check that the token is for this repository, that it may read pull requests and "
                  "issues, and that the organisation has approved it" % where)
        # one number that is not there any more, in a repository that can be read
        gone = name == "one" and (data or {}).get("repository") and all(
            e.get("type") == "NOT_FOUND" and e.get("path") == ["repository", "issueOrPullRequest"] for e in errors)
        if errors and not gone:
            if not repo:
                raise SourceError("gave an error")
            if kinds <= {"NOT_FOUND", "FORBIDDEN", "INSUFFICIENT_SCOPES"}:
                raise SourceError(cannot)
            raise SourceError("gave an error while it read " + where)
        if repo and "." not in name and not data["repository"]:
            raise SourceError(cannot)
        if name == "one" and not errors and data["repository"]["issueOrPullRequest"] is None:
            raise ValueError("nothing there, and no word why")
        return data

    def pages(self, field, connection, more):
        """Everything in all pages of a list. more(cursor) gives the next page."""
        found, seen = [], set()
        while True:
            nodes = connection["nodes"]
            if field in WHOLE and None in nodes:
                raise ValueError("an entry is missing")
            if field == "reviewRequests":       # one that cannot be seen is still a request, not one to me
                nodes = [node or {"requestedReviewer": None} for node in nodes]
            found += [node for node in nodes if node is not None]
            info = connection["pageInfo"]
            if not info["hasNextPage"]:
                return found
            cursor = info["endCursor"]
            if not cursor or cursor in seen:
                raise SourceError("gave the same page of a list twice")
            seen.add(cursor)
            connection = more(cursor)

    def all(self, node, kind, field, repo):
        """A list of a pull request, issue or thread, of which the first page is there."""
        return self.pages(field, node[field], lambda after: self.send(
            "%s.%s" % (kind, field), {"id": node["id"], "after": after}, repo)["node"][field])

    def of_repository(self, name, field, repo, **variables):
        def page(after):
            asked = {"owner": self.owner, "name": repo, "after": after, **variables}
            return self.send(name, asked, repo)["repository"][field]
        return self.pages(field, page(None), page)

    def check_login(self):
        if _login(self.send("viewer", {})["viewer"]) != self.me:
            raise SourceError("did not accept the token as the login of me.github in customer.json")

    def open_pulls(self, repo):
        pulls = self.of_repository("pulls", "pullRequests", repo)
        for pr in pulls:
            pr["reviewRequests"] = self.all(pr, "PullRequest", "reviewRequests", repo)
        return pulls

    def issues(self, repo, wish):
        return [{**issue, "repo": repo} for issue in self.of_repository("issues", "issues", repo, filter=wish)]

    def one(self, repo, number):
        """One pull request or issue, or None when it was deleted or moved to another repository."""
        data = self.send("one", {"owner": self.owner, "name": repo, "number": number}, repo)["repository"]
        thing = data["issueOrPullRequest"]
        if not thing or thing["number"] != number or thing["repository"]["nameWithOwner"] != data["nameWithOwner"]:
            return None
        return {**thing, "repo": repo}

    # --- reading

    def key(self, repo, number):
        key = "%s/%s#%d" % (self.owner, repo, number)
        if not KEY.fullmatch(key):
            raise ValueError("not a number")
        return key

    def mine(self, person):
        return _login(person) == self.me

    def requested(self, requests):
        """Whether one of these requests asks a review of me personally."""
        return any(self.mine(r.get("requestedReviewer")) for r in requests)

    def text(self, text):
        return self.my_name.sub("@you", text or "")

    def link(self, url, key, kind):
        """The address GitHub gives, when it is one of GitHub; otherwise built from the key."""
        if isinstance(url, str) and url.startswith(SITE):
            return url
        owner, repo, number = KEY.fullmatch(key).groups()
        return "%s%s/%s/%s/%s" % (SITE, owner, repo, kind, number)

    def heard(self, node):
        """Whether a comment in the conversation is one to show: not of a bot, and not of a skipped account."""
        author = node.get("author") or {}
        return author.get("__typename") != "Bot" and _login(author) not in self.skip

    def message(self, key, node, talk, at, link, kind="message"):
        author = node.get("author")
        if not re.fullmatch(r"[A-Za-z0-9_+=-]{1,200}", node["id"]):
            raise ValueError("not an id")
        return {"source": "github", "key": "%s/comment/%s" % (key, node["id"]), "thread": key, "kind": kind,
                "author": (author or {}).get("login") or "", "mine": self.mine(author), "ts": at,
                "link": node["url"] if str(node.get("url")).startswith(SITE) else link,
                "text": self.text(node.get("body")), "data": {"discussion": talk}}

    def pull_request(self, key, repo, pr, since):
        """The pull request, and of an open one: what is new in its conversation, what is in its unresolved
        threads, and what I wrote in the others."""
        def every(field):
            return self.all(pr, "PullRequest", field, repo)
        state = STATES[pr["state"]]
        link = self.link(pr["url"], key, "pull")
        mine, requests, reviews = self.mine(pr["author"]), every("reviewRequests"), every("reviews")
        messages, others, unanswered, still_open = [], [], False, []
        if state == "opened":
            talk = [(c, c["createdAt"]) for c in every("comments")]
            talk += [(r, r["submittedAt"]) for r in reviews if r["state"] != "PENDING" and (r["body"] or "").strip()]
            for node, written in talk:
                if not self.heard(node):
                    continue
                at = _time(written)
                others += [] if self.mine(node["author"]) else [at]
                if _time(node["updatedAt"]) >= since:       # new, or edited since
                    messages.append(self.message(key, node, TALK, at, link))
            for thread in every("reviewThreads"):
                notes = [n for n in self.all(thread, "PullRequestReviewThread", "comments", repo)
                         if n["state"] != "PENDING" and _login(n.get("author")) not in self.skip]
                if not notes:
                    continue
                resolved = thread["isResolved"]
                if not resolved:
                    still_open.append(thread["id"])
                    unanswered = unanswered or not self.mine(notes[-1]["author"])
                for note in notes:
                    at = _time(note["publishedAt"] or note["createdAt"])
                    others += [] if self.mine(note["author"]) else [at]
                    if resolved and not self.mine(note["author"]):
                        continue
                    # what I wrote in a resolved one is an answer, but asks nothing any more
                    messages.append(self.message(key, note, thread["id"], at, link, "reply" if resolved else "message"))
        # the latest verdict of each reviewer; who asks for changes and was asked again is waited for
        verdicts = {}
        for review in sorted((r for r in reviews if r["state"] in VERDICTS), key=lambda r: _time(r["submittedAt"])):
            if not self.mine(review["author"]):
                verdicts[_login(review["author"]) or review["id"]] = review["state"]
        again = {_login(r.get("requestedReviewer")) for r in requests}
        changes = any(v == "CHANGES_REQUESTED" and who not in again for who, v in verdicts.items())
        reviewed = any(not self.mine(r["author"]) and r["state"] not in ("PENDING", "DISMISSED")
                       and not (r["state"] == "COMMENTED" and (r["author"] or {}).get("__typename") == "Bot")
                       for r in reviews)
        asked = not mine and not pr["isDraft"] and self.requested(requests)
        asked_at = None
        if asked:
            events = [_time(e["createdAt"]) for e in every("timelineItems")
                      if e["__typename"] == "ReadyForReviewEvent" or self.mine(e.get("requestedReviewer"))]
            asked_at = max(events, default=None)
        others += [asked_at] if asked_at else []
        record = {"source": "github", "key": key, "thread": key, "kind": "mr",
                  "author": (pr["author"] or {}).get("login") or "", "mine": mine,
                  "ts": max(others) if others else _time(pr["createdAt"]), "link": link, "text": self.text(pr["title"]),
                  "data": {"state": state, "created": _time(pr["createdAt"]), "mine": mine,
                           "has_reviewer": bool(requests) or reviewed, "reviewer_me": asked,
                           "open_notes_for_me": mine and unanswered,
                           "vote_against": -5 if mine and changes else 0,
                           "approved": mine and not requests and not changes and "APPROVED" in verdicts.values(),
                           "approved_says": "approved, not merged yet", "review_asked_at": asked_at,
                           "answered_by_tracker": True,     # a comment does not take me out of the requests
                           **({"open_discussions": sorted(still_open + [TALK])} if state == "opened" else {})}}
        return [record] + messages

    def issue(self, key, repo, issue, since):
        """The issue as a ticket, and what is new in its comments."""
        link = self.link(issue["url"], key, "issues")
        assignees = [a["login"] for a in self.all(issue, "Issue", "assignees", repo)]
        mine, author = self.mine(issue["author"]), (issue["author"] or {}).get("login") or ""
        # my own id as customer.json writes it: the rules compare it as it is
        assignee = self.login if any(a.lower() == self.me for a in assignees) else (assignees + [""])[0]
        state = issue["issueState"]
        data = {"status": state.lower(), "category": {"OPEN": "new", "CLOSED": "done"}[state],
                "priority": "", "in_sprint": False, "assignee": assignee,
                "creator": self.login if mine else author, "created": _time(issue["createdAt"])}
        records = [{"source": "github", "key": key, "thread": key, "kind": "ticket", "author": author, "mine": mine,
                    "ts": _time(issue["updatedAt"]), "link": link, "text": self.text(issue["title"]), "data": data}]
        for comment in self.all(issue, "Issue", "comments", repo):
            if self.heard(comment) and _time(comment["updatedAt"]) >= since:
                records.append(self.message(key, comment, TALK, _time(comment["createdAt"]), link))
        return records
