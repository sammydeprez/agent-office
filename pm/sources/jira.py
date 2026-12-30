"""Jira Cloud: my open tickets, the team's, and what changed around me, with the new comments."""
import base64
import re

from pm import config
from pm.http import CUT, SourceError, get_json
from pm.sources import my_id, reading, setting, stamp

DAY = 86400
FIRST = 14 * DAY            # how far back the first run looks
OVERLAP = 3600
KEY = re.compile(r"[A-Z][A-Z0-9_]{0,19}-[0-9]{1,9}")
FIELDS = "summary,status,priority,assignee,creator,created,updated"
MINE = "statusCategory != Done AND (assignee = currentUser() OR creator = currentUser())"
# text ~ currentUser() finds mentions; commenting on a ticket normally makes one a watcher
INVOLVED = ('updated >= "-%dm" AND (assignee = currentUser() OR reporter = currentUser() '
            "OR creator = currentUser() OR watcher = currentUser() OR text ~ currentUser())")
TOO_DEEP = "(this comment could not be read, open it in Jira)"
BLOCKS = ("paragraph", "heading", "codeBlock", "tableRow")


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("Jira"):
        jira = _Jira(customer)
        jira.check_login()
        try:
            since = float(position) - OVERLAP
        except ValueError:
            since = now - FIRST
        if since > now - OVERLAP:       # the clock was wrong: nobody knows what was read
            since = now - FIRST
        tickets = {}
        for issue in jira.search(MINE):
            tickets[issue["key"]] = issue
        team = customer["sources"]["jira"].get("team_query")
        if team:
            for issue in jira.search(team):
                tickets[issue["key"]] = issue
        # minutes back from now: a date in a query would be read in the time zone of the profile
        involved = jira.search(INVOLVED % (max(int((now - since) // 60), 0) + 1))
        for issue in involved:
            tickets[issue["key"]] = issue
        moved = []
        for key in known:
            if KEY.fullmatch(key) and key not in tickets:
                issue = jira.issue(key)
                if issue:
                    tickets.setdefault(issue["key"], issue)
                    if issue["key"] != key:
                        moved.append(jira.left_behind(key, issue))
        records = [jira.ticket(issue) for issue in tickets.values()] + moved
        for key in dict.fromkeys(issue["key"] for issue in involved):
            records += jira.comments(key, since)
        return records, str(now), {}


def _key(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise ValueError("not a ticket key")
    return value


class _Jira:
    def __init__(self, customer):
        self.url = setting(customer, "jira", "url").rstrip("/")
        self.me = my_id(customer, "jira")
        login = "%s:%s" % (setting(customer, "jira", "email"), config.secret(customer["id"], config.SECRETS["jira"]))
        self.headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
        self.sprint = customer["sources"]["jira"].get("sprint_field")
        self.fields = FIELDS + ("," + self.sprint if self.sprint else "")

    def get(self, path, params):
        return get_json(self.url, path, params, self.headers)[0]

    def check_login(self):
        """Jira can answer a token that expired as it answers a stranger: no error, and no tickets."""
        if self.get("/rest/api/3/myself", {}).get("accountId") != self.me:
            raise SourceError("did not accept the token as the login of me.jira in customer.json")

    def search(self, jql):
        found, token, seen = [], None, set()
        while True:
            params = {"jql": jql, "fields": self.fields, "maxResults": 100}
            if token:
                params["nextPageToken"] = token
            data = self.get("/rest/api/3/search/jql", params)
            for issue in data["issues"]:
                _key(issue["key"])
                found.append(issue)
            token = data.get("nextPageToken")
            if not token:
                if data.get("isLast") is False:
                    raise SourceError("did not give the next page of a search")
                return found
            if token in seen:
                raise SourceError("gave the same page of a search twice")
            seen.add(token)

    def issue(self, key):
        """One ticket, or None when it no longer exists."""
        try:
            issue = self.get("/rest/api/3/issue/" + key, {"fields": self.fields})
        except SourceError as e:
            if e.status == 404:
                return None
            raise
        _key(issue["key"])
        return issue

    def ticket(self, issue):
        fields, key = issue["fields"], issue["key"]
        creator = fields.get("creator") or {}
        sprints = fields.get(self.sprint) or [] if self.sprint else []
        data = {"status": fields["status"]["name"], "category": fields["status"]["statusCategory"]["key"],
                "priority": (fields.get("priority") or {}).get("name") or "",
                "in_sprint": any(sprint.get("state") == "active" for sprint in sprints),
                "assignee": (fields.get("assignee") or {}).get("accountId") or "",
                "creator": creator.get("accountId") or "", "created": stamp(fields["created"])}
        return {"source": "jira", "key": key, "thread": key, "kind": "ticket",
                "author": creator.get("displayName") or "", "mine": data["creator"] == self.me,
                "ts": stamp(fields["updated"]), "link": "%s/browse/%s" % (self.url, key),
                "text": fields.get("summary") or "", "data": data}

    def left_behind(self, key, issue):
        """A moved ticket under its old key: nobody's, so that the to-do there closes, and the rest
        when the ticket is finished."""
        record = self.ticket({**issue, "key": key})
        record["data"].update(assignee="", creator="")
        return {**record, "mine": False}

    def comments(self, key, since):
        """The comments written or edited since then."""
        records, start = [], 0
        while True:
            data = self.get("/rest/api/3/issue/%s/comment" % key, {"startAt": start, "maxResults": 100})
            page = data["comments"]
            for comment in page:
                if stamp(comment.get("updated") or comment["created"]) >= since:
                    records.append(self.comment(key, comment))
            start += len(page)
            if start >= data["total"]:
                return records
            if not page:
                raise SourceError("did not give all comments of a ticket")

    def comment(self, key, comment):
        cid, author = str(comment["id"]), comment.get("author") or {}
        if not re.fullmatch(r"[0-9]+", cid):
            raise ValueError("not a comment id")
        try:
            text = plain(comment.get("body"))
        except RecursionError:
            text = TOO_DEEP
        return {"source": "jira", "key": "%s/comment/%s" % (key, cid), "thread": key, "kind": "message",
                "author": author.get("displayName") or "", "mine": author.get("accountId") == self.me,
                "ts": stamp(comment["created"]), "link": "%s/browse/%s?focusedCommentId=%s" % (self.url, key, cid),
                "text": text, "data": {}}


def plain(document):
    """The text of an Atlassian Document Format document, one line per paragraph. RecursionError when it is
    nested too deeply, also when http.parse_json had to cut it off."""
    parts = []

    def walk(node):
        kind, attrs = node.get("type"), node.get("attrs") or {}
        if CUT in node or CUT in attrs:
            raise RecursionError
        if kind == "text":
            parts.append(node.get("text", ""))
        elif kind == "hardBreak":
            parts.append("\n")
        else:       # a mention, emoji, status or card says what it is in its attributes
            parts.append(str(attrs.get("text") or attrs.get("url") or attrs.get("shortName") or ""))
        for child in node.get("content") or []:
            walk(child)
        if kind in BLOCKS:
            parts.append("\n")

    walk(document or {})
    return "\n".join(line.strip() for line in "".join(parts).split("\n") if line.strip())
