"""GitLab: the open merge requests I wrote or must review, and their discussions: what others wrote
in unresolved ones, and everything I wrote."""
import re
import urllib.parse

from pm import config
from pm.http import SourceError, get_json
from pm.sources import my_id, reading, setting, stamp

# the full reference of a merge request, such as group/project!7; no part can be "." or ".."
MOVED = "moved"
KEY = re.compile(r"((?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*)!([0-9]{1,10})")


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("GitLab"):
        gitlab = _GitLab(customer)
        gitlab.check_login()
        found, moved = {}, []
        for who in ("author_id", "reviewer_id"):
            for mr in gitlab.pages("/api/v4/merge_requests", {who: gitlab.me, "scope": "all", "state": "opened"}):
                found[_key(mr)] = mr
        for key in known:
            if KEY.fullmatch(key) and key not in found:
                mr = gitlab.merge_request(key)      # it left the queries: read it for its final state
                if mr == MOVED:
                    moved.append(gitlab.left_behind(key, now))
                elif mr:
                    found[_key(mr)] = mr
        records = moved
        for key, mr in found.items():
            records += gitlab.records(key, mr)
        return records, str(now), {}


def _key(mr):
    key = mr["references"]["full"]
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError("not a merge request reference")
    return key


def _path(key):
    """The API path of a merge request, from a checked key."""
    project, iid = KEY.fullmatch(key).groups()
    return "/api/v4/projects/%s/merge_requests/%s" % (urllib.parse.quote(project, safe=""), iid)


class _GitLab:
    def __init__(self, customer):
        self.url = setting(customer, "gitlab", "url").rstrip("/")
        self.me = my_id(customer, "gitlab")
        self.headers = {"PRIVATE-TOKEN": config.secret(customer["id"], "gitlab")}

    def check_login(self):
        if not self.mine(get_json(self.url, "/api/v4/user", {}, self.headers)[0]):
            raise SourceError("did not accept the token as the login of me.gitlab in customer.json")

    def pages(self, path, params):
        """Everything in all pages of a list."""
        found, page = [], 1
        while True:
            data, headers = get_json(self.url, path, {**params, "per_page": 100, "page": page}, self.headers)
            if not isinstance(data, list):
                raise ValueError("not a list")
            found += data
            following = headers.get("X-Next-Page")
            if following == "":
                return found
            if following is None or int(following) <= page:
                raise SourceError("did not say which page comes next")
            page = int(following)

    def merge_request(self, key):
        """One merge request, MOVED when its project moved, or None when it no longer exists."""
        try:
            return get_json(self.url, _path(key), {}, self.headers)[0]
        except SourceError as e:
            if e.status == 404:
                return None
            if e.status and 300 <= e.status < 400:
                return MOVED            # a renamed or transferred project; the queries give the new key
            raise

    def mine(self, person):
        return str((person or {}).get("id")) == self.me

    def link(self, key):
        return "%s/%s/-/merge_requests/%s" % ((self.url,) + KEY.fullmatch(key).groups())

    def left_behind(self, key, now):
        """A moved merge request under its old key: closed there, so that its items close."""
        return {"source": "gitlab", "key": key, "thread": key, "kind": "mr", "author": "", "mine": False, "ts": now,
                "link": self.link(key), "text": "",
                "data": {"state": "closed", "mine": False, "reviewer_me": False, "has_reviewer": False,
                         "open_notes_for_me": False}}

    def records(self, key, mr):
        """The merge request, what others wrote in its unresolved discussions, and all I wrote."""
        link = self.link(key)
        discussions = self.pages(_path(key) + "/discussions", {}) if mr["state"] == "opened" else []
        mine, reviewers = self.mine(mr["author"]), mr.get("reviewers") or []
        messages, others, unanswered = [], [], False
        for discussion in discussions:
            notes = [n for n in discussion["notes"] if not n["system"]]
            others += [stamp(n["created_at"]) for n in notes if not self.mine(n["author"])]
            unresolved = any(n.get("resolvable") and not n.get("resolved") for n in notes)
            unanswered = unanswered or (unresolved and not self.mine(notes[-1]["author"]))
            for note in notes:
                if not (unresolved or self.mine(note["author"])):   # my reply counts also once resolved
                    continue
                number = int(note["id"])
                messages.append({
                    "source": "gitlab", "key": "%s/note/%d" % (key, number), "thread": key, "kind": "message",
                    "author": note["author"].get("name") or "", "mine": self.mine(note["author"]),
                    "ts": stamp(note["created_at"]), "link": "%s#note_%d" % (link, number),
                    "text": note.get("body") or "", "data": {}})
        record = {"source": "gitlab", "key": key, "thread": key, "kind": "mr",
                  "author": mr["author"].get("name") or "", "mine": mine,
                  # not updated_at: that moves with my own notes too
                  "ts": max(others) if others else stamp(mr["created_at"]), "link": link, "text": mr["title"],
                  "data": {"state": mr["state"], "mine": mine, "has_reviewer": bool(reviewers),
                           "reviewer_me": any(self.mine(r) for r in reviewers),
                           "open_notes_for_me": mine and unanswered}}
        return [record] + messages
