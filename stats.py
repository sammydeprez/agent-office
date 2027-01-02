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
import statistics
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

import hours

READ_BY = "times 2"     # the rules by which logs and repos are read here; all is read again under a new name
NEAR = 600              # your time: what lies between two things you did, when it is at most this long
ALONE = 120             # and what something counts that you did longer after the one before it
LONG_WAIT = 8 * 3600    # a night, not a wait: counted apart
STALE = 2 * 86400       # a last fetch older than this is said
FEW = 5                 # under so many tickets a median says nothing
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
create table if not exists waits (a real, source, session blob, folder blob, customer, b real, primary key (a, source, session, folder)) without rowid;
create table if not exists merges (origin blob, kind, number, customer, repo, day, ticket not null default '', space not null default '', began real, c blob,
    primary key (origin, kind, number));
create table if not exists tickets (customer, ticket, space, began real, rounds integer, primary key (customer, ticket, space));
create table if not exists branches (customer, b blob, ticket, space, source, primary key (customer, b, ticket, space, source)) without rowid;
create table if not exists repos (customer, repo, fetched real, failed real, mark blob, primary key (customer, repo));
"""
# space: whose workspace has the ticket, see hours.space_of. b, c, session, folder: hashes, only to know something again

# the branches that work is merged into, and that a release or a sync goes between
LONG_LIVED = r"(?:main|master|trunk|dev|develop|development|staging|stage|uat|prod|production)"
SYNC = re.compile(rf"(?:{LONG_LIVED}|releases?[/-].*|.*back-?merge.*)", re.I)
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)[: ]+(#\d+\b(?:(?:\s*(?:,|&|\band\b))+\s*#\d+\b)*)", re.I)
BRANCH = re.compile(r"\bbranch(?:\*\*)?:?\s+(?:\*\*)?`?((?:[\w.-]+/)+[\w.-]*\w)", re.I)      # as a brief or report names it

# how the report of a builder names its rounds: "## Round 2" is the first fix, "## Fix round 1" as well
HEADING = re.compile(r"^#{1,2} (.+)$", re.M)
FIX_ROUND = re.compile(r"\bfix round (\d+(?:\.\d+)*(?:-\d+)?)\b", re.I)
ROUND = re.compile(r"(?:((?:G|(?:Part|Phase|Group|Stage) ?)\w+)[\s,·:]+)?round (\d{1,2})\b(?!-)", re.I)
TITLE_ROUND = re.compile(r"\(builder\).*(?<!fix )\bround (\d{1,2})\b(?!-)", re.I)
FIX_FILE = re.compile(r"fix-(?:round-)?(\d[\d.-]*)")
WITH_STATUS = re.compile(r"\s*# [^\n]*\n\s*Status:")     # the form that has a heading for each round after the first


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
            self.found.append(("insert or ignore into waits values (?, 'log', ?, ?, ?, ?)", (a, _session(st["session"]), cwd_key, place[0], end)))

    def write(self, key):
        for query, values in self.found:
            self.db.execute(query, values)


class _Within:
    """The record inside one transaction: what would be one for each log is a part of it."""
    PART = {"begin immediate": "savepoint log", "commit": "release log", "rollback": "rollback to log"}

    def __init__(self, db):
        self.db, self.executemany = db, db.executemany

    def execute(self, query, *values):
        return self.db.execute(self.PART.get(query, query), *values)


def _session(name):
    """Of a session, as the office names it: by the start of its id."""
    return hours._hash("session", str(name)[:8])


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
            # a terminal is known by its address, which a log does not have
            source, who = ("page", _session(q.get("address"))) if q.get("viewOnly") else ("terminal", hours._hash("terminal", q.get("address")))
            db.execute("insert or ignore into waits values (?, ?, ?, ?, ?, ?)", (a, source, who, hours._hash(q["cwd"]), customer, b))


# ----- tickets, from their folders -----

def rounds_of(reports, files=()):
    """The fix rounds of a ticket, from the texts of its builder's reports and the names of the other files in its folder;
    None when they do not tell. The same round can be there in two ways: it is the way that names the most."""
    if not reports:
        return None
    rounds, fixes, told = set(), set(), False
    for text in reports:
        told = told or bool(WITH_STATUS.match(text))
        for heading in HEADING.findall(text):
            fixes.update(FIX_ROUND.findall(heading))
            named, titled = ROUND.match(heading), TITLE_ROUND.search(heading)
            if named or titled:
                rounds.add((str(named.group(1) or "").lower(), int(named.group(2))) if named else ("", int(titled.group(1))))
    briefed = {found.group(1) for found in map(FIX_FILE.fullmatch, files) if found}
    return max(sum(n > 1 for _, n in rounds), len(fixes), len(briefed)) if told or rounds or fixes or briefed else None


def _read_tickets(db, places):
    """Keeps of each ticket since when it is worked on, its fix rounds, and the first branch that its brief and each report
    of its builder name: the one that is built there. A ticket in parts has a folder with a report for each."""
    for ticket, holders in places.workspaces().items():
        for holder in holders:
            customer, space = places(str(holder))[0], hours.space_of(ticket, holder)
            began, reports, named = None, [], set()
            files = [f for part in ("tickets", "archive") for f in sorted((holder / ".agent-work" / part / ticket).glob("*.md"))]
            for file in files:
                builder = re.fullmatch(r"builder(?:-.+)?", file.stem)
                try:
                    began = min(filter(None, (began, file.stat().st_mtime)))
                    text = file.read_text(errors="replace") if builder or file.stem == "brief" else ""
                except OSError:
                    continue
                reports += [text] if builder else []
                found = BRANCH.search(text) if file.stem in ("brief", "builder") else None
                named |= {(found.group(1), file.stem)} if found else set()
            for file in (f for part in ("tickets", "archive") for f in (holder / ".agent-work" / part / ticket).glob("*/builder.md")):
                with contextlib.suppress(OSError):
                    found = BRANCH.search(file.read_text(errors="replace"))
                    named |= {(found.group(1), "builder")} if found else set()
            db.execute("insert into tickets values (?, ?, ?, ?, ?) on conflict (customer, ticket, space) do update set "
                       "began = min(coalesce(began, excluded.began), coalesce(excluded.began, began)), "
                       "rounds = max(coalesce(rounds, excluded.rounds), coalesce(excluded.rounds, rounds))",
                       (customer, ticket, space, began, rounds_of(reports, [f.stem for f in files])))
            if files or named:
                db.execute("delete from branches where customer = ? and ticket = ? and space = ?", (customer, ticket, space))
            db.executemany("insert or ignore into branches values (?, ?, ?, ?, ?)", [(customer, _branch(b), ticket, space, source) for b, source in named])


# ----- merge requests, from git -----

def _git(repo, *args):
    """What a git command that only reads says. Nothing is fetched, also not what a partial clone lacks; and it is this
    repo or none, not one around it."""
    env = {**{k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}, "GIT_NO_LAZY_FETCH": "1",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_CEILING_DIRECTORIES": str(Path(repo).parent)}
    return subprocess.run(["git", "-c", "log.showSignature=false", "-C", str(repo), *args], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, check=True).stdout.decode(errors="replace")


def _branch(name):
    return hours._hash("branch", name.lower())


def _words(name):
    return sorted(re.findall(r"\w+", name.lower()))


def read_merge(subject, body, parents, committer):
    """(kind, number, branch, title) of the merge request that a commit merges, or None. "(#12)" behind a subject is one
    only in a squash by GitHub itself: written by hand it is the issue that the commit is about. The kind is whose number
    it is: a repo that moved has two of them."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    title = lines[0] if lines else ""
    found = re.match(r"Merge pull request (#?)(\d+) from (\S+)", subject)
    if found and found.group(1):                 # GitHub names the owner before the branch, Azure DevOps does not
        return "github", found.group(2), found.group(3).split("/", 1)[-1], title
    if found:
        return "azure", found.group(2), found.group(3), title
    numbers = re.findall(r"^See merge request \S*!(\d+)\s*$", body, re.M)
    if numbers:
        branch = re.match(r"Merge branch '([^']+)'", subject)
        return "gitlab", numbers[-1], branch.group(1) if branch else "", title if branch else subject
    found = re.match(r"Merged PR (\d+): (.*)", subject)
    if found:
        return "azure", found.group(1), "", found.group(2)
    found = re.search(r"^(.*)\(#(\d+)\)$", subject)
    if found and parents == 1 and committer == "noreply@github.com":
        return "github", found.group(2), "", found.group(1)
    return None


def evidence(branch, title, body, ids):
    """Every ticket that a merge request names, in its branch, title or text. Only when that is one, it is certain. A
    plain number has to stand as "#12" in the title, behind "closes" in the text, or at the start of a part of the
    branch. A name without a digit is made of words that any text may use: only the whole branch can name it. The
    longest first: in SHOP-1-followup it is not SHOP-1 that is named. A key of a tracker counts also without a folder."""
    texts, hits = [branch, title, body], set()
    words = lambda x: [rf"(?<![A-Za-z0-9]){x}(?![A-Za-z0-9])"] * 3
    numbered = [t for t in ids if any(c.isdigit() for c in t) and (len(t) > 3 or t.isdigit())]
    look = [(t, [rf"(?<![\w!#])#{t}\b|(?:^|/){t}(?=-|$)", rf"(?<![\w!#])#{t}\b", r"(?!)"]
             if t.isdigit() else words(re.escape(t))) for t in sorted(numbered, key=lambda t: (-len(t), t))]
    look += [(None, words(prefix + r"-\d+")) for prefix in sorted({t.split("-")[0] for t in ids if hours.TRACKER.fullmatch(t)})]
    closed = {n for clause in CLOSES.findall(body) for n in re.findall(r"\d+", clause)}
    hits |= closed if closed & set(ids) else set()       # with a ticket in it, every number there is one that is named
    for ticket, patterns in look:
        for n, pattern in enumerate(patterns):
            found = re.findall(pattern, texts[n], re.I)
            if found:
                hits |= {ticket} if ticket else {x.upper() for x in found}
                texts[n] = re.sub(pattern, " ", texts[n], flags=re.I)
    last = hours._slug(branch.rsplit("/", 1)[-1])
    return hits | {t for t in ids if t not in numbered and "-" in t and hours._slug(t) in (last, re.sub(r"^\d+-", "", last))}


class Repo:
    """One repo under the root, and what it takes to read its merges."""

    def __init__(self, path, customer):
        self.path, self.customer, self.name = path, customer, path.name

    def origin(self):
        """What tells this repo from others, whatever its folder is called; None when it has no origin."""
        try:
            url = _git(self.path, "config", "remote.origin.url").strip()
        except subprocess.CalledProcessError:            # not set
            return None
        return hours._hash("origin", re.sub(r"^\w+://|^[^@/]*@|\.git/?$", "", re.sub(r"^(\w+://)[^@/]*@", r"\1", url)).replace(":", "/").strip("/").lower())

    def history(self, refs, since):
        """The commits that came on a long-lived branch itself, each once. What came with a branch that was merged into
        it is not there: that was delivered by that merge."""
        found = {}
        for tip in sorted(set(refs.values())):
            log = _git(self.path, "log", "--first-parent", f"--since={int(since)}",
                       "--format=%x01%H%x00%P%x00%an%x00%ae%x00%ce%x00%ct%x00%s%x00%b", tip, "--")
            for commit in log.split("\x01")[1:]:
                name, parents, author, mail, committer, at, subject, body = commit.split("\0", 7)
                found[name] = (int(at), name, parents.split(), author, mail, committer, subject, body)
        return sorted(found.values())

    def side(self, commit):
        """(author, address, when) of the commits that a merge brought: without what a long-lived branch had before."""
        at, _, parents = commit[:3]
        tips = {_git(self.path, "rev-list", "-1", "--first-parent", f"--before={at - 1}", tip, "--").strip() for tip in set(self.beside.values())}
        for without in (sorted(tips - {""}), ()):        # all of it was there: the same work going to a second branch
            made = [line.split("\0") for line in _git(self.path, "log", "--no-merges", "--format=%an%x00%ae%x00%at", parents[1], "^" + parents[0],
                                                      *("^" + tip for tip in without), "--").splitlines()]
            if made:
                break
        return made

    def refs(self):
        """{branch: commit} of the long-lived branches of origin. And in self.beside also of those that are called after
        one, such as feat/cloud-dev: nothing is delivered there, but what it has was not made in a later merge."""
        found, self.beside = {}, {}
        for line in _git(self.path, "for-each-ref", "refs/remotes/origin", "--format=%(refname) %(objectname) %(symref)").splitlines():
            name, commit, points = (line.split(" ") + [""])[:3]
            if name == "refs/remotes/origin/HEAD":       # the default branch, whatever its name is
                name = points or name
            branch = name[len("refs/remotes/origin/"):]
            if re.fullmatch(LONG_LIVED, branch, re.I) or line.startswith("refs/remotes/origin/HEAD "):
                found[branch] = commit
            if re.fullmatch(rf"(?:.*[/_-])?{LONG_LIVED}", branch, re.I) or branch in found:
                self.beside[branch] = commit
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


def _ids_for(db, repo, root):
    """{ticket: its space} of what a merge in this repo can name: the nearest workspace that has it; else another one of
    the customer when only one has it. A plain number is then only a number of this repo."""
    spaces, near = {}, [folder.name for folder in (repo.path, *repo.path.parents) if folder == root or root in folder.parents]
    for ticket, space in db.execute("select ticket, space from tickets where customer = ?", (repo.customer,)):
        spaces.setdefault(ticket, set()).add(space)
    found = {}
    for ticket, has in spaces.items():
        here = [s for s in ("", *near) if s in has] or (list(has) if len(has) == 1 and not ticket.isdigit() else [])
        if here:
            found[ticket] = here[0]
    return found


def _read_repo(db, repo, refs, root, start):
    """Keeps your merge requests of one repo that were merged since the record began. What git still has is worked out
    anew when something changed, so that a better answer replaces the one before."""
    ids, origin = _ids_for(db, repo, root), repo.origin()
    branches = db.execute("select b, ticket, space, source from branches where customer = ? order by 1, 2, 3, 4", (repo.customer,)).fetchall()
    mark = hours._hash(READ_BY, json.dumps([sorted(x.items()) for x in (refs, repo.beside, ids)]), branches, start, origin)
    known = db.execute("select mark from repos where customer = ? and repo = ?", (repo.customer, repo.name)).fetchone()
    if known and known[0] == mark:
        return mark
    yours, groups, found = repo.you(), {}, []
    for commit in repo.history(refs, start - BEFORE):
        merge = read_merge(commit[6], commit[7], len(commit[2]), commit[5])
        if merge:
            groups.setdefault(merge[:2], []).append((commit, *merge[2:]))
    for (kind, number), copies in groups.items():
        if any(SYNC.fullmatch(branch) for _, branch, _ in copies):
            continue
        # all copies of one tell which ticket it is, also one that reached a second branch later
        hits = set().union(*(evidence(branch, title, commit[7], ids) for commit, branch, title in copies))
        if not hits:
            names = {_branch(branch) for _, branch, _ in copies if branch}
            by = lambda source: {(ticket, space) for b, ticket, space, where in branches if b in names and where == source}
            tied = by("builder") or by("brief")          # a brief also names the branches of others
        else:
            tied = {(ticket, ids.get(ticket)) for ticket in hits}
        ticket, space = tied.pop() if len(tied) == 1 else ("", "")
        if space is None:                        # a key without a folder
            ticket, space = "", ""
        if copies[0][0][0] < start:              # only tells that its ticket is older than the record
            if ticket:
                found.append(("insert into tickets values (?, ?, ?, ?, null) on conflict (customer, ticket, space) do update set "
                              "began = min(coalesce(began, excluded.began), excluded.began)", (repo.customer, ticket, space, copies[0][0][0])))
            continue
        for commit, _, _ in copies:
            at, name, parents, author, address = commit[:5]
            made = repo.side(commit) if len(parents) > 1 else [(author, address, None)]
            mine = [when for who, mail, when in made if yours(who, mail)]
            if mine and 2 * len(mine) >= len(made):      # of what it brought at least half is yours, whoever merged it
                c, began = hours._hash("commit", name), min(map(int, mine)) if len(parents) > 1 else None
                # a repo that moved has the merges of before in its history: they are the same ones
                found += [("delete from merges where c = ? and origin != ?", (c, origin)),
                          ("insert into merges values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) on conflict (origin, kind, number) do update set "
                           "customer = excluded.customer, repo = excluded.repo, day = min(day, excluded.day), ticket = excluded.ticket, "
                           "space = excluded.space, began = excluded.began, c = excluded.c",
                           (origin, kind, number, repo.customer, repo.name, hours._day(at), ticket, space, began, c))]
                break
        else:
            found.append(("delete from merges where origin = ? and kind = ? and number = ?", (origin, kind, number)))
    for query, values in found:
        db.execute(query, values)
    return mark


def _read_repos(db, places, now, start):
    """One repo that cannot be read keeps what is known of it, and is named."""
    before = {(c, r): (fetched, failed) for c, r, fetched, failed in db.execute("select customer, repo, fetched, failed from repos")}
    clones, rows = {}, []
    for path in sorted(places.repos()):
        repo = Repo(path, places(str(path))[0])
        try:
            refs = repo.refs()
            if refs:
                fetched = repo.fetched(refs)
                clones.setdefault(repo.origin() or str(path), []).append((fetched or 0, str(path), repo, refs, fetched))
        except (OSError, subprocess.SubprocessError, ValueError):
            fetched, since = before.get((repo.customer, repo.name), (None, None))
            rows.append((repo.customer, repo.name, fetched, since or now, None))
    for same in clones.values():
        _, _, repo, refs, fetched = max(same, key=lambda x: x[:2])       # of two clones the one that was fetched last
        try:
            rows.append((repo.customer, repo.name, fetched, None, _read_repo(db, repo, refs, places.root, start)))
        except (OSError, subprocess.SubprocessError, ValueError):
            rows.append((repo.customer, repo.name, fetched, before.get((repo.customer, repo.name), (None, None))[1] or now, None))
    db.execute("delete from repos")
    db.executemany("insert or replace into repos values (?, ?, ?, ?, ?)", rows)


# ----- one count -----

def count(db, places, claude, questions, now):
    """Takes in what is new, after the hours were. All of it is one transaction: until it is whole, and when it breaks
    off, what the last count found is what is shown. The hours stay as they are, and a failure is told."""
    db.executescript(SCHEMA)
    db.execute("begin immediate")
    try:
        inside = _Within(db)
        hours.read_claude(Times(inside, places, hours._windows(questions)), Path(claude))
        _from_the_page(inside, places, questions)
        _read_tickets(inside, places)
        start = _record_start(db)
        if start is not None:
            _read_repos(inside, places, now, start)
        for k, v in (("stats counted", now), ("stats failed", None), ("stats run", None)):
            hours._meta(db, k, v)
        db.execute("commit")
    except BaseException as e:
        db.execute("rollback")
        hours._meta(db, "stats failed", json.dumps({"at": now, "why": type(e).__name__}))
        hours._meta(db, "stats run", None)
        raise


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
    """(day, customer, seconds) of each wait that began in this time. What the page recorded is the same wait as one in a
    log, or as another one of the page, when they overlap and are of one session or one terminal. Of a terminal a log
    knows the folder only: a wait there that lies within the one of the log is that one, for one terminal. Two agents
    that wait at once are two."""
    found, kept = db.execute("select a, b, customer, source, session, folder from waits where a < ? and b >= ? order by source, a", (end, start)), []
    for a, b, customer, source, who, folder in found.fetchall():         # the log, the page, then the terminals
        beside = [w for w in kept if a < w["b"] and b > w["a"]] if source != "log" else []
        same = next((w for w in beside if who in (w["who"], w["terminal"])), None)
        if not same and source == "terminal":
            same = next((w for w in beside if w["folder"] == folder and w["terminal"] is None and a >= w["a"] - 5 and b <= w["b"] + 5), None)
            if same:
                same["terminal"] = who
        if not same:
            kept.append({"a": a, "b": b, "customer": customer, "who": who, "folder": folder, "terminal": who if source == "terminal" else None})
    return [(hours._day(w["a"]), w["customer"], w["b"] - w["a"]) for w in kept if w["a"] >= start]


LACKS = {"began before": "may have begun before the record", "goes on": "went on after the month", "no hours": "no recorded hours",
         "two of a name": "hours that can also be of another ticket with its name", "not built": "no builder's hours found for it"}


def _unsure(db):
    """{definition: {ticket (customer, ticket, space): the first day of it}} of agents that worked on two or more, and also
    without a ticket for a minute or longer: that time can be of each."""
    found = {}
    for d, customer, ticket, space, day in db.execute(
            "select t.def, t.customer, t.ticket, t.space, min(l.day) from ties t join (select def, k, customer, min(day) day from loose where ticket = '' "
            "group by def, k, customer having sum(active) >= 60) l on l.def = t.def and l.k = t.k and l.customer = t.customer "
            "where (select count(*) from ties o where o.def = t.def and o.k = t.k and o.customer = t.customer) > 1 group by 1, 2, 3, 4"):
        found.setdefault(d, {})[customer, ticket, space] = day
    return found


def _part():
    return {"active": 0, "cost": 0, "unpriced": set()}


def _tickets(db, month):
    """(the delivered tickets, {customer: what else its month has}). A ticket is delivered in the month of its last merge
    and has all of its hours, "month" those of this month only; "lacks" says why it is not in the median, or is "";
    "unsure" whether there are hours that are not certain: these are not in it, and the first of them was on the day
    "doubt". What else there is: "loose" without a ticket, "double" on a name that two tickets have, "other" on a ticket
    without a merge in this month."""
    found, others = {}, {}
    for customer, ticket, space, merges, merged, began in db.execute(
            "select customer, ticket, space, count(*), max(day), min(began) from merges where ticket != '' group by customer, ticket, space"):
        if merged.startswith(month):
            found[customer, ticket, space] = {"customer": customer, "ticket": ticket, "space": space, "first": "", "last": "", "merged": merged,
                                              "merges": merges, **_part(), "built": 0, "month": _part(), "rounds": None, "began": [began]}
    names, known, unsure = {}, {}, _unsure(db)
    for *key, space in db.execute("select def, customer, repo, ticket, space from spaces"):
        names.setdefault(tuple(key), set()).add(space)
    for customer, ticket, space, began, rounds in db.execute("select customer, ticket, space, began, rounds from tickets"):
        known.setdefault((customer, ticket), set()).add(space)
        if (customer, ticket, space) in found:
            found[customer, ticket, space].update(rounds=rounds)
            found[customer, ticket, space]["began"].append(began)
    chosen = hours._chosen(db)
    doubt, double = {}, set()
    for d in set(chosen.values()):
        for key, day in unsure.get(d, {}).items():
            doubt[key] = min(day, doubt.get(key, day))
    cursor = db.execute("select * from rows")
    columns = [c[0] for c in cursor.description]
    for row in (dict(zip(columns, values)) for values in cursor):
        if chosen.get(row["day"]) != row["def"]:
            continue
        customer, name = row["customer"], row["ticket"]
        # an old day has no record of whose workspace it was
        spaces = names.get((row["def"], customer, row["repo"], name)) or known.get((customer, name)) or {""}
        ticket = found.get((customer, name, next(iter(spaces)))) if name and len(spaces) == 1 else None
        if name and len(spaces) > 1:             # two tickets of one name: these hours can be of each
            for key in ((customer, name, space) for space in spaces):
                double.add(key)
                doubt[key] = min(row["day"], doubt.get(key, row["day"]))
        here = row["day"].startswith(month)
        to = ([ticket, ticket["month"]] if here else [ticket]) if ticket else []
        if here and not ticket:
            kind = "loose" if not name else "double" if len(spaces) > 1 else "other"
            to.append(others.setdefault(customer, {"other": _part(), "double": _part(), "loose": _part()})[kind])
        for part in to:
            part["active"] += row["active"]
            hours._add_cost(part, row)
        if ticket:
            ticket["first"], ticket["last"] = min(ticket["first"] or row["day"], row["day"]), max(ticket["last"], row["day"])
            ticket["built"] += row["active"] if work_of(row["role"]) == "building" else 0
    start = _record_start(db)
    for key, ticket in found.items():
        committed, *written = ticket.pop("began")
        # a commit can tell that it began before the record, not that it did not
        began = [x for x in (*written, committed if committed and committed < start else None) if x is not None]
        ticket.update(unsure=key in doubt, doubt=doubt.get(key, ""))
        # or nothing says since when it is worked on, and it was on the first day of the record
        ticket["old"] = min(began, default=0 if ticket["first"] == hours._day(start) else start) < start
        ticket["lacks"] = ("no hours" if not ticket["active"] and key not in double
                           else "began before" if ticket["old"]
                           else "goes on" if ticket["last"][:7] > month
                           # something was merged, so it was built: in hours that could not be tied to it
                           else "" if ticket["built"] else "two of a name" if key in double else "not built")
    return sorted(found.values(), key=lambda t: (t["customer"], t["merged"], t["ticket"], t["space"])), others


def _spread(values):
    return {"median": statistics.median(values), "average": statistics.mean(values), "least": min(values), "most": max(values)} if values else None


def _ready(db, store):
    """(when this was last counted, what went wrong since). None: never, also in a record from before there was this."""
    meta = dict(db.execute("select k, v from meta where k like 'stats %'"))
    problem = json.loads(meta["stats failed"]) if "stats failed" in meta else None
    if not problem and "stats run" in meta and not hours._counting(store):      # killed halfway
        problem = {"at": meta["stats run"], "why": "broke off"}
    return meta.get("stats counted"), problem


def report(store, month):
    """The report of the hours, with "about" for each customer: what else there is to say, as (label, figures,
    explanation). And under "stats" when that was counted, what went wrong since, and the repos that could not be read."""
    nothing = {"counted": None, "problem": None, "failed": []}
    if not (Path(store) / "hours.db").is_file():
        return {**hours.report(store, month), "stats": nothing}
    with hours.reading(store) as db:             # the hours and this, of one moment
        got = hours.report(store, month, db=db)
        if got["first"]:
            return {**got, "stats": nothing}
        counted, problem = _ready(db, store)
        failed = []
        if counted is not None:
            found = _about(db, month, counted)
            if found.keys() - {c["customer"] for c in got["customers"]}:       # without any hours, and yet something to say
                got = hours.report(store, month, sorted(found), db)
            for c in got["customers"]:
                c["stats"] = summary(c, **{**NOTHING, **found.get(c["customer"], {})}, start=_record_start(db))
                c["about"] = lines(c["stats"])
            failed = [{"customer": cid, "repo": repo} for cid, repo in db.execute("select customer, repo from repos where failed is not null order by 1, 2")]
    return {**got, "stats": {"counted": counted, "problem": problem, "failed": failed}}


NOTHING = {"merges": (), "tickets": (), "others": {"other": _part(), "double": _part(), "loose": _part()}, "own": 0, "waits": (), "behind": ()}


def _behind(db, month, counted):
    """{customer: its repos of which merges can be missing}: those that could not be read, and those with a last fetch of
    over two days before the count, or before the end of the month."""
    found, end = {}, _edges(month)[1]
    for cid, repo, fetched, failed in db.execute("select customer, repo, fetched, failed from repos order by repo"):
        if failed or fetched and fetched < min(end, counted - STALE):
            found.setdefault(cid, []).append({"repo": repo, "fetched": fetched, "failed": bool(failed)})
    return found


def _about(db, month, counted):
    """{customer: what NOTHING names} of a month."""
    (start, end), found = _edges(month), {}
    of = lambda cid: found.setdefault(cid, {"merges": [], "tickets": [], "own": 0, "waits": []})
    for cid, repo, ticket, space in db.execute("select customer, repo, ticket, space from merges where day like ?", (month + "%",)):
        of(cid)["merges"].append((repo, ticket, space))
    tickets, others = _tickets(db, month)
    for ticket in tickets:
        of(ticket["customer"])["tickets"].append(ticket)
    for cid, parts in others.items():
        of(cid)["others"] = parts
    for (_, cid), seconds in own_time(db, start, end).items():
        of(cid)["own"] += seconds
    for _, cid, seconds in _waits(db, start, end):
        of(cid)["waits"].append(seconds)
    for cid, repos in _behind(db, month, counted).items():
        if cid in found or any(b["failed"] for b in repos):
            of(cid)["behind"] = repos
    return found


def _add(parts):
    return {"active": sum(p["active"] for p in parts), "cost": sum(p["cost"] for p in parts), "unpriced": sorted(set().union(*(p["unpriced"] for p in parts)))}


def _before(tickets, key):
    """What these tickets have in other months than that of their merge."""
    return sum(t[key] - t["month"][key] for t in tickets)


def summary(c, merges, tickets, others, own, waits, behind, start=None):
    """The figures of one customer in a month. c: its report of the hours; start: when the record began."""
    whole, left = [t for t in tickets if not t["lacks"]], [t for t in tickets if t["lacks"]]
    priced, rounds = [t["cost"] for t in whole if not t["unpriced"]], [t["rounds"] for t in tickets if t["rounds"] is not None]
    short, used = [s for s in waits if s <= LONG_WAIT], {repo for repo, _, _ in merges} | {t["repo"] for t in c["tickets"]}
    timed, month = [t for t in left if t["active"]], max((t["merged"][:7] for t in tickets), default="")
    kinds, outside = dict.fromkeys(KINDS, 0), {**others, "left": _add([t["month"] for t in left])}
    for a in c["agents"]:
        kinds[work_of(a["role"])] += a["active"]
    percents = hours._minutes([6000 * s / c["active"] for s in kinds.values()], 100) if c["active"] else []
    return {"merges": len(merges), "tied": sum(bool(m[1]) for m in merges), "tickets": len(tickets), "whole": len(whole),
            "later": len({m[1:] for m in merges if m[1]} - {(t["ticket"], t["space"]) for t in tickets}),
            "lacks": {why: n for why in LACKS for n in [sum(t["lacks"] == why for t in tickets)] if n},
            "active": _spread([t["active"] for t in whole]), "cost": _spread(priced), "priced": len(priced),
            "unsure": sum(t["unsure"] for t in whole), "earlierWhole": _before(whole, "active"),
            # the others with recorded hours, and how many tickets have any
            "left": {"n": len(timed), "active": statistics.mean(t["active"] for t in timed), "cost": None if any(t["unpriced"] for t in timed)
                     else statistics.mean(t["cost"] for t in timed)} if timed else None,
            "recorded": len(whole) + sum(bool(t["active"]) or t["lacks"] == "two of a name" for t in left),
            # all hours of this month and those of the delivered tickets in other months; and what can be missing in that
            "every": {"active": c["active"] + _before(tickets, "active"), "cost": c["cost"] + _before(tickets, "cost"),
                      "unpriced": sorted({*c["unpriced"], *_add(tickets)["unpriced"]})},
            "lost": [f"hours from before {_day_name(start)}"] * bool(start and any(t["old"] for t in tickets))
                    + ["earlier hours that are not certain"] * any(t["unsure"] and t["doubt"][:7] < month or start and hours._day(start)[:7] < month
                                                                   and t["lacks"] in ("no hours", "not built") for t in tickets),
            "others": _before(tickets, "active"), "after": any(t["last"][:7] > month for t in tickets),
            "outside": {**_add(outside.values()), "parts": {k: x["active"] for k, x in outside.items()}},
            "all": c["active"],
            "ownMin": hours.whole_minutes(own), "work": [(kind, n) for kind, n in zip(KINDS, percents) if n],
            "codex": any(a["role"] == "codex" for a in c["agents"]),
            "rounds": _spread(rounds), "roundsOf": len(rounds), "waits": _spread(short), "waitsN": len(short),
            "nights": len(waits) - len(short), "behind": [b for b in behind if b["failed"] or b["repo"] in used]}


def work_of(role):
    return WORK.get(role.rsplit(":", 1)[-1], "other")


def long_time(seconds):
    """Hours and minutes; under ten minutes also seconds."""
    return hours.hm(hours.whole_minutes(seconds)) if seconds >= 600 else f"{int(seconds // 60)} min {int(seconds % 60)} s" if seconds >= 60 \
        else f"{round(seconds)} s"


def roughly(minutes):
    """An estimate looks like one: half hours from two hours on, five minutes below."""
    return hours.hm(30 * round(minutes / 30)) if minutes >= 120 else hours.hm(5 * round(minutes / 5)) if minutes >= 5 else "Under 5 min"


def _count_of(n, one, more=None):
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def _day_name(at):
    return time.strftime("%d %B", time.localtime(at)).lstrip("0")


def missing_text(behind, short=True):
    """Of which repos merges can be missing, and why. One that could not be read is always named."""
    when, named = {}, 0
    for b in sorted(behind, key=lambda b: (not b["failed"], b["fetched"] or 0)):
        if b["failed"] or not short or named < 3:
            when.setdefault("could not be read" if b["failed"] else "fetched on " + _day_name(b["fetched"]), []).append(b["repo"])
            named += 1
    more = f", and {len(behind) - named} more" if len(behind) > named else ""
    return "; ".join(f"{', '.join(repos)}: {what}" for what, repos in when.items()) + more + "."


def lines(s):
    """What there is to say about one customer, as (label, figures, explanation): the same on the page and in the
    terminal."""
    out, have = [], lambda n: "has" if n == 1 else "have"

    def both(key):                               # of the hours and the price, where there is one
        return long_time(s["active"][key]) + (f" and {hours.dollars(s['cost'][key])}" if s["cost"] else "")
    if s["merges"]:
        left, later = s["merges"] - s["tied"], s["later"]
        text = f"{_count_of(s['merges'], 'merge request')} merged" + (f", {_count_of(s['tickets'], 'ticket')}." if s["tickets"] or not later else ".")
        more = [f"{'Its ticket counts' if s['merges'] == 1 else _count_of(later, 'ticket counts', 'tickets count')} in the month of {'its' if later == 1 else 'their'} last merge."] if later else []
        if not s["tied"]:
            text, more = f"{_count_of(left, 'merge request')} merged.", [f"{'It' if left == 1 else 'None'} could {'not ' * (left == 1)}be tied to a ticket for certain."]
        elif left:
            more.append(f"{_count_of(left, 'merge request')} could not be tied to a ticket for certain.")
        out.append(("Delivered", text, " ".join(more)))
    if s["behind"]:
        out.append(("Delivered, maybe more", "", "Merges after the last fetch are not counted. " + missing_text(s["behind"])))
    if s["ownMin"]:
        out.append(("Your own time (estimate)", ("About " if s["ownMin"] >= 5 else "") + roughly(s["ownMin"]) + ",",
                    "from when you typed in Claude Code and answered. Without meetings, calls, mail, reading and what you typed in Codex."))
    every, known = s["every"], 2 * s["tied"] >= s["merges"]      # with less than that, no price per ticket
    if s["whole"] and known:
        before = f" With {'its' if s['whole'] == 1 else 'their'} hours of earlier months." if s["earlierWhole"] >= 60 else ""
        price = " at list price" if s["cost"] else ""
        some = f", the price over {s['priced']}: a model of the others has no price" if s["priced"] < s["whole"] and s["cost"] else ""
        least = "at least " if s["unsure"] else ""
        doubt = f" {s['unsure']} of {_count_of(s['whole'], 'ticket')} {have(s['unsure'])} hours that are not certain and not counted." if least else ""
        average = f"{'average ' if s['whole'] > 1 else ''}{least}{both('average')}{price}{some}."
        if 2 * s["whole"] < s["recorded"]:
            o, a, c = s["left"], s["active"], s["cost"]
            more = o and o["active"] > a["average"]           # those left out are the larger ones
            out.append(("Per ticket", f"Known for only {s['whole']} of {_count_of(s['tickets'], 'ticket')}: {average}", "Not a usual price" + (
                f": the {o['n']} left out took {long_time(o['active'])}" + (f" and {hours.dollars(o['cost'])}" if c and o["cost"] is not None else "")
                + " on average." if more else ".") + doubt + before))
        elif s["whole"] >= FEW:
            a, c = s["active"], s["cost"]
            out.append(("Per ticket", f"Half took {least or 'more than '}{both('median')}{price} (the median). Average {least}{both('average')}.",
                        f"From {long_time(a['least'])} to {long_time(a['most'])}" + (f", and {hours.dollars(c['least'])} to {hours.dollars(c['most'])}" if c else "")
                        + f". Over {s['whole']} of {_count_of(s['tickets'], 'ticket')}{some}.{doubt}{before}"))
        else:
            out.append(("Per ticket", f"{_count_of(s['whole'], 'ticket')}: {average}", "Too few for a usual price." + doubt + before))
        if s["outside"]["active"] >= 60:
            o = s["outside"]
            say = {"other": "on tickets without a merge that is known to be theirs this month", "double": "on a name that two tickets have",
                   "loose": "without a ticket", "left": "on tickets left out"}
            out.append(("Not in those figures", f"{long_time(o['active'])}, {100 * o['active'] / s['all']:.0f}% of this month's active time, "
                        f"and {hours.money(o)} at list price:",
                        ", ".join(f"{long_time(o['parts'][k])} {text}" for k, text in say.items() if o["parts"][k] >= 1)
                        + ". A price from the figures per ticket alone is too low."))
    if s["tickets"] and every["active"]:
        n, left, few = s["tickets"], s["merges"] - s["tied"], s["tickets"] - s["whole"]
        under = lambda key: every[key] / n < s[key]["average"] - 1e-6
        figures, text = f"{'' if every['unpriced'] else hours.dollars(every['cost'] / n) + ' and '}{long_time(every['active'] / n)} a ticket.", ""
        if not known:
            figures = f"not given: only {s['tied']} of {_count_of(s['merges'], 'merge request')} could be tied to a ticket."
        elif s["whole"] and (under("active") or s["cost"] and not every["unpriced"] and under("cost")):
            figures = f"not given: it would come out under the average, as {few} of {_count_of(n, 'ticket')} {have(few)} no or few recorded hours."
        else:
            theirs = ", and the hours of these tickets in other months" if s["after"] else ", and the earlier hours of these tickets"
            text = ("This" if s["lost"] else "An upper limit: this") + " month's work that is not finished is in it" + (theirs if s["others"] >= 60 else "")
            text += f"; {' and '.join(s['lost'])} are not." if s["lost"] else "."
            if left:
                text += (f" {_count_of(left, 'merge request')} without a certain ticket {'is not counted as a ticket' if left == 1 else 'are not counted as tickets'}, "
                         "so it can be lower.")
        out.append(("All hours over the delivered tickets", figures, text))
    if s["lacks"] and known:
        out.append(("Left out of the figures per ticket", "", ", ".join(f"{_count_of(n, 'ticket')} ({LACKS[why]})" for why, n in s["lacks"].items()) + "."))
    if s["work"]:
        said = {"building": " of active time", REVIEWING: " (with all of Codex)" if s["codex"] else ""}
        out.append(("Agents' work", ", ".join(f"{kind} {n}%{said.get(kind, '')}" for kind, n in s["work"]).capitalize().replace("codex", "Codex") + ".", ""))
    if s["rounds"]:
        r = s["rounds"]
        out.append(("Fix rounds", f"Median {r['median']:g} a ticket" + (f", from {r['least']} to {r['most']}" if r["least"] != r["most"] else "") + ",",
                    f"as the builders' reports name them. Known for {s['roundsOf']} of {_count_of(s['tickets'], 'ticket')}."))
    if s["waitsN"] or s["nights"]:
        text = f"At least {_count_of(s['waitsN'], 'time')}, median {long_time(s['waits']['median'])}." if s["waitsN"] else ""
        text += f" {_count_of(s['nights'], 'wait')} over 8 hours, counted apart." if s["nights"] else ""
        out.append(("Waited for you", text.strip(), "Only where the time of your answer is known, so it may have been more often."))
    return out


def problem_text(stats):
    """Why these figures are behind, or an empty string."""
    p, stamp = stats["problem"], lambda at: time.strftime("%d %b %H:%M", time.localtime(at))
    what = "Delivered work, your own time and waits "
    if not p:
        return ""
    if stats["counted"] is None:
        return what + f"could not be counted at {stamp(p['at'])} ({p['why']}). There are none yet."
    return what + f"were last counted at {stamp(stats['counted'])}; the count of {stamp(p['at'])} failed ({p['why']}). What is newer is missing."


def failed_text(stats, customer=None):
    """The repos that could not be read, or an empty string."""
    repos = [f["repo"] for f in stats["failed"] if customer is None or f["customer"] == customer]
    return f"Merges can be missing. Could not be read at the last count: {', '.join(repos)}." if repos else ""


COLUMNS = ("own_time_estimate_seconds", "own_time_estimate_hours", "merge_requests", "waits_for_you", "waited_for_you_seconds",
           "waits_over_8_hours", "merges_may_be_missing")


def csv_text(store, month, customer=None):
    """The CSV of the hours, with what is known of a whole day behind its columns. Each figure can be added up."""
    days, behind = {}, {}

    def put(day, cid, column, n):
        days.setdefault((day, cid), dict.fromkeys(COLUMNS[:-1], 0))[column] += n
    if not (Path(store) / "hours.db").is_file():
        return hours.csv_text(store, month, customer)
    with hours.reading(store) as db:
        counted = _ready(db, store)[0]
        if counted is not None:
            start, end = _edges(month)
            for (day, cid), seconds in own_time(db, start, end).items():
                put(day, cid, "own_time_estimate_seconds", round(seconds))
                put(day, cid, "own_time_estimate_hours", round(round(seconds) / 3600, 4))
            for day, cid in db.execute("select day, customer from merges where day like ?", (month + "%",)):
                put(day, cid, "merge_requests", 1)
            for day, cid, seconds in _waits(db, start, end):
                put(day, cid, "waits_for_you" if seconds <= LONG_WAIT else "waits_over_8_hours", 1)
                put(day, cid, "waited_for_you_seconds", round(seconds) if seconds <= LONG_WAIT else 0)
            behind = {cid: hours.safe(missing_text(repos, short=False)) for cid, repos in _behind(db, month, counted).items()}
        row = lambda day, cid: [*days.get((day, cid), dict.fromkeys(COLUMNS[:-1], 0)).values(), behind.get(cid, "")]
        return hours.csv_text(store, month, customer, (COLUMNS, days, row), work_of, db)


REST = "(not on a delivered ticket)"


def tickets_csv(store, month, customer=None):
    """A row per ticket whose last merge was in this month, with all of its hours: the list to work out a price with. And
    a row per customer with the rest of its month, so that the columns of this month add up to the whole of it."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(("customer", "ticket", "first_day", "last_day", "merged_day", "merge_requests", "active_seconds", "active_hours",
                     "cost_usd_list_price", "price_known", "fix_rounds", "in_median", "why_not_in_median", "hours_certain", "active_seconds_this_month",
                     "active_hours_this_month", "cost_usd_this_month", "workspace", "recorded_from", "recorded_to", "merges_may_be_missing"))
    if not (Path(store) / "hours.db").is_file():
        return out.getvalue()
    with hours.reading(store) as db:
        counted = _ready(db, store)[0]
        if counted is None:
            return out.getvalue()
        (tickets, others), behind = _tickets(db, month), _behind(db, month, counted)
        recorded = hours.report(store, month, db=db)["recorded"] or ["", ""]
    for cid in sorted({t["customer"] for t in tickets} | others.keys()):
        if customer is not None and cid != customer:
            continue
        missing = hours.safe(missing_text(behind[cid], short=False)) if cid in behind else ""

        def write(name, known, whole, here, rounds, why, certain="", space=""):
            figures = lambda p: (round(p["active"], 1), round(p["active"] / 3600, 4), "" if p["unpriced"] and not p["cost"] else round(p["cost"], 6))
            writer.writerow((hours.safe(cid or "no customer"), hours.safe(name), *known, *figures(whole), "no" if whole["unpriced"] else "yes", rounds,
                             "no" if why else "yes", why, certain, *figures(here), hours.safe(space), *recorded, missing))
        for t in tickets:
            if t["customer"] == cid:
                write(t["ticket"], (t["first"], t["last"], t["merged"], t["merges"]), t, t["month"], "" if t["rounds"] is None else t["rounds"],
                      LACKS.get(t["lacks"], ""), "no" if t["unsure"] else "yes", t["space"])
        rest = _add(others.get(cid, NOTHING["others"]).values())
        if rest["active"] or rest["cost"]:
            write(REST, ("", "", "", ""), rest, rest, "", "no delivered ticket")
    return out.getvalue()
