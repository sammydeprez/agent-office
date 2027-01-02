"""What stands beside the hours of hours.py: merge requests and tickets delivered, your own time (an estimate), the
share of reviewing and the fix rounds, and how long agents waited for you.

It is kept in the same hours.db, in tables of its own, and never touches those of the hours. Kept are times, numbers
and names of customers, repos and tickets: no title, branch, text or path. What was recorded stays when a log, a
ticket folder or a repo is removed. Git is only read: nothing is fetched, and no server is asked.
"""
import contextlib
import csv
import io
import json
import os
import re
import sqlite3
import statistics
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

import hours

READ_BY = "times 1"     # the rules by which logs and repos are read here; all is read again under a new name
NEAR = 600              # your time: what lies between two things you did, when it is at most this long
ALONE = 120             # and what something counts that you did longer after the one before it
LONG_WAIT = 8 * 3600    # a night, not a wait: counted apart
STALE = 2 * 86400       # a last fetch older than this is said
BEFORE = 90 * 86400     # so far back before the record merges are looked at, for tickets that began before it

# what kind of work a role does; one that is not here is "other". Codex runs as a reviewer: see the README
REVIEWING, COORDINATING = "reviewing", "coordinating"
KINDS = ("building", REVIEWING, COORDINATING, "other")
WORK = {
    "builder": "building",
    **dict.fromkeys(("reviewer", "code-reviewer", "security-reviewer", "database-reviewer", "python-reviewer", "typescript-reviewer",
                     "react-reviewer", "codex", "codex-reviewer", "codex-adversarial", "ux-expert", "ui-expert", "verifier",
                     "qa-tester", "cost-checker", "infra-checker"), REVIEWING),
    **dict.fromkeys(hours.MANAGERS, COORDINATING),
}

SCHEMA = """
create table if not exists actions (at real primary key, customer, kind) without rowid;
create table if not exists waits (a real, customer, source, b real, primary key (a, customer, source)) without rowid;
create table if not exists links (k blob, number, customer, ticket, primary key (k, number, customer, ticket)) without rowid;
create table if not exists merges (customer, repo, number, day, ticket not null default '', began real, primary key (customer, repo, number));
create table if not exists tickets (customer, ticket, began real, rounds integer, primary key (customer, ticket));
create table if not exists repos (customer, repo, fetched real, failed real, mark blob, primary key (customer, repo));
"""

# the branches that work is merged into, and that a release or a sync goes between
LONG_LIVED = r"(?:main|master|trunk|dev|develop|development|staging|stage|uat|prod|production)"
SYNC = re.compile(rf"(?:{LONG_LIVED}|releases?[/-].*|.*back-?merge.*)", re.I)
BRANCH = re.compile(r"\bbranch(?:\*\*)?:?\s+(?:\*\*)?`?((?:[\w.-]+/)+[\w.-]*\w)", re.I)      # as a brief or report names it
ROUND = re.compile(r"^## Round (\d{1,2})\b(?!-)", re.M)
KEY_LIKE = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")        # the key of a tracker: the same ticket in every workspace


# ----- times, from the logs -----

class Times(hours.Counter):
    """Reads the logs of Claude Code once more, by the rules of the hours, and keeps only when you did something and
    when an agent waited for you. Each is known by its time, so that a copy in another log counts once."""

    def __init__(self, db, places, windows):
        super().__init__(db, places, windows, READ_BY)

    def clear(self):
        super().clear()
        self.found = []

    def new(self, *parts):
        return True

    def add(self, *args, **figures):
        pass

    def work(self, *args, **more):
        pass

    def count_typed(self, at, place):
        self.found.append(("insert or ignore into actions values (?, ?, ?)", (at, place[0], "message")))

    def claude(self, st, d):
        self.line = d
        if d.get("cwd"):
            st["at"] = list(self.places(d["cwd"]))
        if d.get("type") == "pr-link" and st.get("at"):
            customer, _, ticket = self.ticket(st, st["at"])
            if ticket and d.get("prRepository") and d.get("prNumber"):
                self.found.append(("insert or ignore into links values (?, ?, ?, ?)",
                                   (_remote_key(d["prRepository"]), str(d["prNumber"]), customer, ticket)))
        super().claude(st, d)

    def tool_step(self, st, a, b, place, model, waits, mark, cwd_key, by_hand=False):
        if not by_hand:
            return
        end = b if mark[0] in hours.QUESTIONS_TO_YOU or self.line.get("toolDenialKind") == "user-rejected" else None
        if end is None:          # you allowed it: the log says when it was done, only the office when you answered
            fit = [w for w in self.windows if hours._seen(w, st, cwd_key, a, b) and hours._fits(w, mark)]
            if len(fit) != 1:
                return
            end = fit[0][2]
        self.found.append(("insert or ignore into actions values (?, ?, ?)", (end, place[0], "answer")))
        if end - a >= 1:         # less is the rest of a few calls that one answer refused
            self.found.append(("insert or ignore into waits values (?, ?, 'log', ?)", (a, place[0], end)))

    def write(self, key):
        for query, values in self.found:
            self.db.execute(query, values)


def _from_the_page(db, places, questions):
    """What you answered on the page: a prompt that stopped an agent was a wait, a reply to one that was done is not."""
    try:
        lines = Path(questions).read_text(errors="replace").splitlines() if questions else []
    except OSError:
        return
    for line in lines:
        try:
            q = json.loads(line)
            if q["status"] != "answered" or q["kind"] not in ("reply", "blocked"):
                continue                # "closed": answered elsewhere, or not by you, or not at all
            a, b, customer = float(q["askedAt"]), float(q["answeredAt"]), places(q["cwd"])[0]
        except (ValueError, KeyError, TypeError):
            continue
        db.execute("insert or ignore into actions values (?, ?, ?)", (b, customer, "page"))
        if q["kind"] == "blocked":
            db.execute("insert or ignore into waits values (?, ?, 'page', ?)", (a, customer, b))


# ----- tickets, from their folders -----

def _workspaces(places):
    """{customer: {ticket: its folders}} of all workspaces."""
    found = {}
    for ticket, folders in places.workspaces().items():
        for folder in folders:
            for part in ("tickets", "archive"):
                path = folder / ".agent-work" / part / ticket
                if path.is_dir():
                    found.setdefault(places(str(folder))[0], {}).setdefault(ticket, []).append(path)
    return found


def _read_tickets(db, spaces):
    """Keeps since when each ticket is worked on and its fix rounds; returns {customer: {branch: its tickets}}, a branch
    being the first one that the brief or the builder's report of a ticket names: the one that is built there."""
    branches = {}
    for customer, tickets in spaces.items():
        for ticket, folders in tickets.items():
            began, rounds = None, None
            for folder in folders:
                for file in folder.glob("*.md"):
                    try:
                        began = min(filter(None, (began, file.stat().st_mtime)))
                        builder = re.fullmatch(r"builder(?:-.+)?", file.stem)
                        text = file.read_text(errors="replace") if builder or file.stem == "brief" else ""
                    except OSError:
                        continue
                    if builder:
                        rounds = (rounds or 0) + len({n for n in map(int, ROUND.findall(text)) if n > 1})
                    named = BRANCH.search(text) if file.stem in ("brief", "builder") else None
                    if named:
                        branches.setdefault(customer, {}).setdefault(named.group(1).lower(), set()).add(ticket)
            db.execute("insert into tickets values (?, ?, ?, ?) on conflict (customer, ticket) do update set "
                       "began = min(coalesce(began, excluded.began), coalesce(excluded.began, began)), "
                       "rounds = max(coalesce(rounds, excluded.rounds), coalesce(excluded.rounds, rounds))", (customer, ticket, began, rounds))
    return branches


# ----- merge requests, from git -----

def _git(repo, *args):
    """What a git command that only reads says. Nothing is fetched, also not what a partial clone lacks; and it is this
    repo or none, not one around it."""
    env = {**{k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}, "GIT_NO_LAZY_FETCH": "1",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_CEILING_DIRECTORIES": str(Path(repo).parent)}
    return subprocess.run(["git", "-c", "log.showSignature=false", "-C", str(repo), *args], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300, check=True).stdout.decode(errors="replace")


def _remote_key(path):
    return hours._hash("remote", str(path).lower())


def _words(name):
    return sorted(re.findall(r"\w+", name.lower()))


def read_merge(subject, body, parents, committer):
    """(number, branch, title) of the merge request that a commit merges, or None. "(#12)" behind a subject is one only
    in a squash by GitHub itself: written by hand it is the issue that the commit is about."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    title = lines[0] if lines else ""
    found = re.match(r"Merge pull request (#?)(\d+) from (\S+)", subject)
    if found:                                    # GitHub names the owner before the branch, Azure DevOps does not
        return found.group(2), found.group(3).split("/", 1)[-1] if found.group(1) else found.group(3), title
    numbers = re.findall(r"^See merge request \S*!(\d+)\s*$", body, re.M)
    if numbers:
        branch = re.match(r"Merge branch '([^']+)'", subject)
        return numbers[-1], branch.group(1) if branch else "", title if branch else subject
    found = re.match(r"Merged PR (\d+): (.*)", subject)
    if found:
        return found.group(1), "", found.group(2)
    found = re.search(r"^(.*)\(#(\d+)\)$", subject)
    if found and parents == 1 and committer == "noreply@github.com":
        return found.group(2), "", found.group(1)
    return None


def _named(ticket):
    """What names this ticket in a title or a branch. A plain number has to stand as "#12", or at the start of a part of
    a branch."""
    return re.compile(rf"(?<![\w!#])#{ticket}\b|(?:^|/){ticket}(?=-|$)" if ticket.isdigit()
                      else rf"(?<![A-Za-z0-9]){re.escape(ticket)}(?![A-Za-z0-9])", re.I)


def _one(tickets, *texts):
    """The one ticket that the texts name. The longest first: in DIT-1-followup it is not DIT-1 that is named."""
    hits = set()
    for ticket in sorted(tickets, key=lambda t: (-len(t), t)):
        for n, text in enumerate(texts):
            left = _named(ticket).sub(" ", text)
            if left != text:
                hits.add(ticket)
                texts = (*texts[:n], left, *texts[n + 1:])
    return hits.pop() if len(hits) == 1 else ""


def _numbered(ids):
    return {t for t in ids if any(c.isdigit() for c in t) and (len(t) > 3 or t.isdigit())}


def by_name(branch, title, ids):
    """The one ticket that the branch or title of a merge request names, or "". One without a digit is made of words
    that a title may just use: only the branch can name it, and only as a whole."""
    numbered = _numbered(ids)
    found = _one(numbered, branch, title)
    last = hours._slug(branch.rsplit("/", 1)[-1])
    words = [t for t in ids - numbered if "-" in t and hours._slug(t) in (last, re.sub(r"^\d+-", "", last))]
    return found or (words[0] if len(words) == 1 else "")


def by_body(body, ids):
    """The one ticket that the text below it names; a plain number only behind "closes"."""
    numbered = _numbered(ids)
    closes = " ".join(re.findall(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)[: ]+(#\d+)\b", body, re.I))
    return _one({t for t in numbered if t.isdigit()}, closes) or _one({t for t in numbered if not t.isdigit()}, body)


class Repo:
    """One repo under the root, and what it takes to read its merges."""

    def __init__(self, path, customer):
        self.path, self.customer, self.name = path, customer, path.name

    def refs(self):
        """{branch: commit} of the long-lived branches of origin."""
        found = {}
        for line in _git(self.path, "for-each-ref", "refs/remotes/origin", "--format=%(refname) %(objectname) %(symref)").splitlines():
            name, commit, points = (line.split(" ") + [""])[:3]
            if name == "refs/remotes/origin/HEAD":       # the default branch, whatever its name is
                name = points or name
            branch = name[len("refs/remotes/origin/"):]
            if re.fullmatch(LONG_LIVED, branch, re.I) or line.startswith("refs/remotes/origin/HEAD "):
                found[branch] = commit
        return found

    def fetched(self, branches):
        """When one of these branches was last fetched, in the repo or a worktree of it; else when it was cloned."""
        git, times = self.path / ".git", []
        for file in (git / "FETCH_HEAD", *git.glob("worktrees/*/FETCH_HEAD")):
            with contextlib.suppress(OSError):
                text = file.read_text(errors="replace")
                if any(f"branch '{b}' of" in text for b in branches):
                    times.append(file.stat().st_mtime)
        for branch in branches:                  # also moved by a fetch that named another branch last, and by a push
            with contextlib.suppress(OSError):
                times.append((git / "logs/refs/remotes/origin" / branch).stat().st_mtime)
        if not times:
            with contextlib.suppress(OSError):
                times.append((git / "packed-refs").stat().st_mtime)
        return max(times, default=None)

    def you(self):
        """Whether a commit is yours: your address in this repo, or your whole name, in any order."""
        def config(name):
            try:
                return _git(self.path, "config", name).strip()
            except subprocess.CalledProcessError:        # not set
                return ""
        name, mail = _words(config("user.name")), config("user.email").lower()
        return lambda who, address: bool(mail and address.lower() == mail or len(name) > 1 and _words(who) == name)

    def remote_key(self):
        with contextlib.suppress(subprocess.CalledProcessError):
            url = _git(self.path, "config", "remote.origin.url").strip()
            found = re.search(r"(?:://[^/]+/|^[^/]*:)(.+?)(?:\.git)?/?$", url)
            return _remote_key(found.group(1)) if found else None
        return None


def _ids_for(repo, places, spaces, recorded):
    """The tickets that a merge in this repo can name: of the workspace around it, and those of the customer that only
    one workspace has. The key of a tracker is the same ticket everywhere."""
    near = places.tickets(repo.path) | recorded.get((repo.customer, repo.name), set())
    return near | {t for t, folders in spaces.get(repo.customer, {}).items() if t not in near
           and (KEY_LIKE.fullmatch(t) or not t.isdigit() and len({f.parent.parent for f in folders}) == 1)}


def _read_repo(db, repo, ids, branches, start):
    """Keeps your merge requests of one repo that were merged since the record began."""
    refs = repo.refs()
    if not refs:
        return
    fetched = repo.fetched(refs)
    mark = hours._hash(READ_BY, json.dumps([sorted(refs.items()), sorted(ids), sorted((b, sorted(t)) for b, t in branches.items())]),
                       db.execute("select count(*) from links").fetchone()[0], start)
    known = db.execute("select mark from repos where customer = ? and repo = ?", (repo.customer, repo.name)).fetchone()
    found = []
    if not known or known[0] != mark:
        yours, key, seen = repo.you(), repo.remote_key(), set()
        log = _git(repo.path, "log", "--reverse", f"--since={int(start - BEFORE)}", "--format=%x01%H%x00%P%x00%an%x00%ae%x00%ce%x00%ct%x00%s%x00%b",
                   *sorted(set(refs.values())), "--")
        for commit in log.split("\x01")[1:]:
            _, parents, author, address, committer, at, subject, body = commit.split("\0", 7)
            parents, at = parents.split(), int(at)
            merge = read_merge(subject, body, len(parents), committer)
            if not merge or SYNC.fullmatch(merge[1]) or merge[0] in seen:
                continue
            number, branch, title = merge
            ticket = by_name(branch, title, ids)
            if at < start:                       # only tells that its ticket is older than the record
                if ticket:
                    found.append(("insert into tickets values (?, ?, ?, null) on conflict (customer, ticket) do update set "
                                  "began = min(coalesce(began, excluded.began), excluded.began)", (repo.customer, ticket, at)))
                continue
            began = None
            if len(parents) > 1:                 # of the merged side most has to be yours; who merged it does not matter
                made = [line.split("\0") for line in _git(repo.path, "log", "--no-merges", "--format=%an%x00%ae%x00%at",
                                                          f"{parents[0]}..{parents[1]}", "--").splitlines()]
                mine = [int(when) for who, mail, when in made if yours(who, mail)]
                if not mine or 2 * len(mine) < len(made):
                    continue
                began = min(mine)
            elif not yours(author, address):
                continue
            if not ticket and key:
                linked = {t for t, in db.execute("select distinct ticket from links where k = ? and number = ? and customer = ?",
                                                 (key, number, repo.customer))}
                ticket = linked.pop() if len(linked) == 1 else ""
            if not ticket:
                built = branches.get(branch.lower(), ())
                ticket = next(iter(built)) if len(built) == 1 else by_body(body, ids)
            seen.add(number)
            found.append(("insert into merges values (?, ?, ?, ?, ?, ?) on conflict (customer, repo, number) do update set "
                          "day = min(day, excluded.day), ticket = case excluded.ticket when '' then ticket else excluded.ticket end, "
                          "began = coalesce(excluded.began, began)", (repo.customer, repo.name, number, hours._day(at), ticket, began)))
    db.execute("begin immediate")
    try:
        for query, values in found:
            db.execute(query, values)
        db.execute("insert or replace into repos values (?, ?, ?, null, ?)", (repo.customer, repo.name, fetched, mark))
        db.execute("commit")
    except BaseException:
        db.execute("rollback")
        raise


# ----- one count -----

def count(db, places, claude, questions, now):
    """Takes in what is new, after the hours were. A failure here leaves the hours as they are, and is told."""
    db.executescript(SCHEMA)
    hours._meta(db, "stats run", now)
    try:
        _count(db, places, Path(claude), questions, now)
    except BaseException as e:
        hours._meta(db, "stats failed", json.dumps({"at": now, "why": type(e).__name__}))
        hours._meta(db, "stats run", None)
        raise
    db.execute("begin immediate")
    for k, v in (("stats counted", now), ("stats failed", None), ("stats run", None)):
        hours._meta(db, k, v)
    db.execute("commit")


def _count(db, places, claude, questions, now):
    hours.read_claude(Times(db, places, hours._windows(questions)), claude)
    spaces = _workspaces(places)
    db.execute("begin immediate")
    try:
        _from_the_page(db, places, questions)
        branches = _read_tickets(db, spaces)
        db.execute("commit")
    except BaseException:
        db.execute("rollback")
        raise
    start = _record_start(db)
    if start is None:
        return
    recorded = {}
    for customer, repo, ticket in db.execute("select distinct customer, repo, ticket from rows where ticket != ''"):
        recorded.setdefault((customer, repo), set()).add(ticket)
    for path in sorted(places.repos()):
        repo = Repo(path, places(str(path))[0])
        try:
            _read_repo(db, repo, _ids_for(repo, places, spaces, recorded), branches.get(repo.customer, {}), start)
        except (OSError, subprocess.SubprocessError, ValueError):       # this repo only: what is known of it stays
            db.execute("insert into repos values (?, ?, null, ?, null) on conflict (customer, repo) do update set failed = excluded.failed",
                       (repo.customer, repo.name, now))


def _record_start(db):
    return db.execute("select min(a) from spans").fetchone()[0]


# ----- what is shown -----

def _edges(month):
    """The first moment of a month and of the next."""
    first = date.fromisoformat(month + "-01")
    after = (first + timedelta(days=31)).replace(day=1)
    return [time.mktime((d.year, d.month, d.day, 0, 0, 0, 0, 0, -1)) for d in (first, after)]


def own_time(db, start, end):
    """{(day, customer): seconds}: all you did for all customers stands on one line in time. What lies between two
    things counts for the later one when that is at most ten minutes, else the later one counts two minutes."""
    found, before = {}, None
    for at, customer in db.execute("select at, customer from actions where at >= ? and at < ? order by at, customer", (start - NEAR - 1, end)):
        gap = at - before if before is not None else NEAR + 1
        before = at
        if at >= start:
            key = (hours._day(at), customer)
            found[key] = found.get(key, 0) + (gap if gap <= NEAR else ALONE)
    return found


def _waits(db, start, end):
    """(day, customer, seconds) of each wait that began in this time. What the page recorded of one in a log is not
    another one."""
    found = db.execute("select a, b, customer, source from waits where a < ? and b >= ? order by a", (end, start)).fetchall()
    logs = [(a, b, customer) for a, b, customer, source in found if source == "log"]
    return [(hours._day(a), customer, b - a) for a, b, customer, source in found if a >= start
            and not (source == "page" and any(c == customer and a <= y and b >= x for x, y, c in logs))]


def _delivered(db, month):
    """The tickets whose last merge was in this month, with all of their hours, each {customer, ticket, first, last,
    merged, merges, active, cost, unpriced, rounds, lacks}; lacks says why its hours are not all there, or is ""."""
    found = {}
    for customer, ticket, merges, merged, began in db.execute(
            "select customer, ticket, count(*), max(day), min(began) from merges where ticket != '' group by customer, ticket"):
        if merged.startswith(month):
            found[customer, ticket] = {"customer": customer, "ticket": ticket, "first": "", "last": "", "merged": merged, "merges": merges,
                                       "active": 0, "built": 0, "cost": 0, "unpriced": set(), "rounds": None, "began": [began]}
    chosen = hours._chosen(db)
    cursor = db.execute("select * from rows where ticket in (select ticket from merges)")
    names = [c[0] for c in cursor.description]
    for row in (dict(zip(names, values)) for values in cursor):
        ticket = found.get((row["customer"], row["ticket"]))
        if ticket and chosen.get(row["day"]) == row["def"]:
            ticket["first"] = min(ticket["first"] or row["day"], row["day"])
            ticket["last"] = max(ticket["last"], row["day"])
            ticket["active"] += row["active"]
            ticket["built"] += row["active"] if work_of(row["role"]) == "building" else 0
            hours._add_cost(ticket, row)
    for customer, ticket, began, rounds in db.execute("select customer, ticket, began, rounds from tickets"):
        if (customer, ticket) in found:
            found[customer, ticket]["rounds"] = rounds
            found[customer, ticket]["began"].append(began)
    start = _record_start(db)
    for ticket in found.values():
        committed, *written = ticket.pop("began")
        # a commit can tell that it began before the record, not that it did not
        began = [x for x in (*written, committed if committed and committed < start else None) if x is not None]
        ticket["unpriced"] = sorted(ticket["unpriced"])
        ticket["lacks"] = ("no hours" if not ticket["active"]
                           # nothing says since when it is worked on, and it was on the first day of the record
                           else "began before" if min(began, default=0 if ticket["first"] == hours._day(start) else start) < start
                           else "goes on" if ticket["last"][:7] > month
                           # something was merged, so it was built: in hours that could not be tied to it
                           else "not built" if not ticket["built"] else "")
    return sorted(found.values(), key=lambda t: (t["customer"], t["merged"], t["ticket"]))


def _spread(values):
    return {"median": statistics.median(values), "least": min(values), "most": max(values)} if values else None


def _ready(db, store):
    """(when this was last counted, what went wrong since). None: never, also in a record from before there was this."""
    meta = dict(db.execute("select k, v from meta where k like 'stats %'"))
    problem = json.loads(meta["stats failed"]) if "stats failed" in meta else None
    if not problem and "stats run" in meta and not hours._counting(store):      # killed halfway
        problem = {"at": meta["stats run"], "why": "broke off"}
    return meta.get("stats counted"), problem


def report(store, month):
    """The report of the hours, with "about" for each customer: what else there is to say, as (label, sentence). And
    under "stats" when that was counted, and what went wrong since."""
    got = hours.report(store, month)
    got["stats"] = {"counted": None, "problem": None}
    if got["first"]:
        return got
    with contextlib.closing(hours._open(store)) as db:
        db.execute("begin")
        counted, problem = _ready(db, store)
        if counted is not None:
            found = _about(db, month, counted)
            if found.keys() - {c["customer"] for c in got["customers"]}:       # without any hours, and yet something to say
                got = hours.report(store, month, sorted(found))
            for c in got["customers"]:
                c["stats"] = summary(c, **found.get(c["customer"], NOTHING))
                c["about"] = lines(c["stats"])
    got["stats"] = {"counted": counted, "problem": problem}
    return got


NOTHING = {"merges": (), "tickets": (), "own": 0, "waits": (), "behind": ()}


def _about(db, month, counted):
    """{customer: what NOTHING names} of a month."""
    (start, end), found = _edges(month), {}
    of = lambda cid: found.setdefault(cid, {"merges": [], "tickets": [], "own": 0, "waits": [], "behind": []})
    for cid, repo, ticket in db.execute("select customer, repo, ticket from merges where day like ?", (month + "%",)):
        of(cid)["merges"].append((repo, ticket))
    for ticket in _delivered(db, month):
        of(ticket["customer"])["tickets"].append(ticket)
    for (_, cid), seconds in own_time(db, start, end).items():
        of(cid)["own"] += seconds
    for _, cid, seconds in _waits(db, start, end):
        of(cid)["waits"].append(seconds)
    for cid, repo, fetched, failed in db.execute("select customer, repo, fetched, failed from repos order by repo"):
        if cid in found and (failed or fetched and fetched < min(end, counted - STALE)):
            found[cid]["behind"].append({"repo": repo, "fetched": fetched, "failed": bool(failed)})
    return found


def summary(c, merges, tickets, own, waits, behind):
    """The figures of one customer in a month. c: its report of the hours."""
    whole = [t for t in tickets if not t["lacks"]]
    priced = [t["cost"] for t in whole if not t["unpriced"]]
    rounds = [t["rounds"] for t in tickets if t["rounds"] is not None]
    short, used = [s for s in waits if s <= LONG_WAIT], {repo for repo, _ in merges} | {t["repo"] for t in c["tickets"]}
    kinds = dict.fromkeys(KINDS, 0)
    for a in c["agents"]:
        kinds[work_of(a["role"])] += a["active"]
    percents = hours._minutes([6000 * s / c["active"] for s in kinds.values()], 100) if c["active"] else []
    return {"merges": len(merges), "tied": sum(bool(ticket) for _, ticket in merges), "tickets": len(tickets), "whole": len(whole),
            "lacks": {why: n for why in LACKS for n in [sum(t["lacks"] == why for t in tickets)] if n},
            "active": _spread([t["active"] for t in whole]), "cost": _spread(priced), "priced": len(priced),
            "loose": sum(t["active"] for t in c["tickets"] if not t["ticket"]), "all": c["active"],
            "ownMin": hours.whole_minutes(own), "work": [(kind, n) for kind, n in zip(KINDS, percents) if n],
            "rounds": _spread(rounds), "roundsOf": len(rounds), "waits": _spread(short), "waited": sum(short), "waitsN": len(short),
            "nights": len(waits) - len(short), "behind": [b for b in behind if b["repo"] in used]}


def work_of(role):
    return WORK.get(role.rsplit(":", 1)[-1], "other")


def long_time(seconds):
    """Hours and minutes; under ten minutes also seconds."""
    return hours.hm(hours.whole_minutes(seconds)) if seconds >= 600 else f"{int(seconds // 60)} min {int(seconds % 60)} s" if seconds >= 60 \
        else f"{round(seconds)} s"


def _count_of(n, one, more=None):
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def _day_name(at):
    return time.strftime("%d %B", time.localtime(at)).lstrip("0")


LACKS = {"began before": "began before the record, or may have", "goes on": "went on after the month", "no hours": "no recorded hours",
         "not built": "no building under it: that was not tied to a ticket"}


def lines(s):
    """What there is to say about one customer, as (label, sentence): the same on the page and in the terminal."""
    out = []
    if s["merges"]:
        left = s["merges"] - s["tied"]
        out.append(("Delivered", f"{_count_of(s['merges'], 'merge request')} merged, {_count_of(s['tickets'], 'ticket')}."
                    + (f" {_count_of(left, 'merge request')} without a ticket: not certain which." if left else "")))
    if s["active"]:
        a, c = s["active"], s["cost"]
        text = f"Median {long_time(a['median'])} active" + (f" and {hours.dollars(c['median'])} at list price" if c else "")
        if s["whole"] > 1:
            text += f", from {long_time(a['least'])} to {long_time(a['most'])}" + (f" and {hours.dollars(c['least'])} to {hours.dollars(c['most'])}" if c else "")
        text += f". Over {_count_of(s['whole'], 'ticket')}"
        text += f", the price over {s['priced']}: a model of the others has no price" if s["priced"] < s["whole"] else ""
        out.append(("Per ticket", text + "."))
    if s["lacks"]:
        out.append(("Left out of the median", ", ".join(f"{_count_of(n, 'ticket')} ({LACKS[why]})" for why, n in s["lacks"].items()) + "."))
    if s["active"] and s["loose"] >= 60:
        out.append(("Without a ticket", f"{long_time(s['loose'])} of the active time, {100 * s['loose'] / s['all']:.0f}%. It is not in the figures per ticket."))
    if s["ownMin"]:
        out.append(("Your own time", f"About {hours.hm(s['ownMin'])}, an estimate from when you typed and answered. "
                                     "Without meetings, calls, mail and reading."))
    if s["work"]:
        out.append(("Agents' work", ", ".join(f"{kind} {n}%" for kind, n in s["work"]).capitalize() + "."))
    if s["rounds"]:
        r = s["rounds"]
        out.append(("Fix rounds", f"Median {r['median']:g} a ticket" + (f", from {r['least']} to {r['most']}" if r["least"] != r["most"] else "")
                    + f". Known for {s['roundsOf']} of {_count_of(s['tickets'], 'ticket')}."))
    if s["waitsN"] or s["nights"]:
        text = f"Median {long_time(s['waits']['median'])}, {_count_of(s['waitsN'], 'time')}, {long_time(s['waited'])} in all." if s["waitsN"] else ""
        text += f" {_count_of(s['nights'], 'wait')} over 8 hours, counted apart." if s["nights"] else ""
        out.append(("Waited for you", text.strip()))
    if s["behind"]:
        when = {}
        for b in s["behind"]:
            when.setdefault("could not be read at the last count" if b["failed"] else "last fetched on " + _day_name(b["fetched"]), []).append(b["repo"])
        out.append(("Merges can be missing", "; ".join(f"{', '.join(repos)}: {what}" for what, repos in when.items()) + "."))
    return out


def problem_text(stats):
    """Why these figures are behind, or an empty string."""
    p = stats["problem"]
    return (f"Delivered work, your own time and waits could not be counted at {time.strftime('%d %b %H:%M', time.localtime(p['at']))} ({p['why']})."
            if p else "")


COLUMNS = ("own_time_estimate_seconds", "merge_requests", "waits_for_you", "waited_for_you_seconds", "waits_over_8_hours")


def csv_text(store, month, customer=None):
    """The CSV of the hours, with what is known of a whole day behind its columns. Each of them can be added up."""
    days = {}

    def put(day, cid, column, n):
        days.setdefault((day, cid), [0] * len(COLUMNS))[COLUMNS.index(column)] += n
    with contextlib.closing(hours._open(store)) as db:
        db.execute("begin")
        if _ready(db, store)[0] is not None:
            start, end = _edges(month)
            for (day, cid), seconds in own_time(db, start, end).items():
                put(day, cid, "own_time_estimate_seconds", round(seconds))
            for day, cid in db.execute("select day, customer from merges where day like ?", (month + "%",)):
                put(day, cid, "merge_requests", 1)
            for day, cid, seconds in _waits(db, start, end):
                put(day, cid, "waits_for_you" if seconds <= LONG_WAIT else "waits_over_8_hours", 1)
                put(day, cid, "waited_for_you_seconds", round(seconds) if seconds <= LONG_WAIT else 0)
    return hours.csv_text(store, month, customer, (COLUMNS, days), work_of)


def tickets_csv(store, month, customer=None):
    """A row per ticket whose last merge was in this month, with all of its hours: the list to work out a price with."""
    with contextlib.closing(hours._open(store)) as db:
        db.execute("begin")
        tickets = _delivered(db, month) if _ready(db, store)[0] is not None else []
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(("customer", "ticket", "first_day", "last_day", "merged_day", "merge_requests", "active_seconds", "active_hours",
                     "cost_usd_list_price", "fix_rounds", "complete", "why_not_complete"))
    for t in tickets:
        if customer is None or t["customer"] == customer:
            writer.writerow((hours.safe(t["customer"] or "no customer"), hours.safe(t["ticket"]), t["first"], t["last"], t["merged"], t["merges"],
                             round(t["active"], 1), round(t["active"] / 3600, 4), "" if t["unpriced"] or not t["active"] else round(t["cost"], 6),
                             "" if t["rounds"] is None else t["rounds"], "no" if t["lacks"] else "yes", LACKS.get(t["lacks"], "")))
    return out.getvalue()
