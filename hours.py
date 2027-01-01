"""How long the agents themselves worked, per day and customer, counted from the logs of Claude Code and Codex.

Active is the time from one step to the next inside a turn: the model thinks or writes, or a tool runs. Left out is
the time before a message, a question to you, a permission prompt that you answered, waiting for another agent or
on a timer, and what comes after a session broke off.

What is kept, in hours.db, holds figures, names of customers, repos, tickets, roles and models, and what is needed to
read only what is new: no text of a message, prompt, command or file, and no path. It only ever grows, so that a day
stays when its logs are deleted. Each log is taken in with one transaction: a crash loses and doubles nothing.
"""
import calendar
import contextlib
import csv
import fcntl
import hashlib
import io
import json
import os
import re
import sqlite3
import time
from pathlib import Path

DEFINITION = 1          # of "active" and of the other figures; count again under a new number when a rule changes
TOOL_CAP = 900          # a tool step longer than this counts for this long, and is flagged
MODEL_LIMIT = 900       # a longer wait for the model is a session that broke off: left out, and counted as such
KEPT_LOGS = 29          # days of logs that Claude Code surely still has: a new definition covers those fully

# List prices in dollars per million tokens: (input, output, cache read, 5-minute cache write, 1-hour cache write).
# As on PRICES_OF at platform.claude.com/docs/en/about-claude/pricing and developers.openai.com/api/docs/pricing.
# OpenAI's writes are its 30-minute and 12-hour ones. Only exact models: another one has no price.
PRICES_OF = "2027-01-01"
PRICES = {
    **dict.fromkeys(("claude-fable-5-2", "claude-mythos-5-2"), (8, 40, 0.20, 10, 16)),
    **dict.fromkeys(("claude-fable-5-1", "claude-mythos-5-1"), (10, 50, 0.25, 12.50, 20)),
    **dict.fromkeys(("claude-fable-5", "claude-mythos-5"), (10, 50, 1, 12.50, 20)),
    **dict.fromkeys(("claude-opus-5-6", "claude-opus-5-5"), (4, 20, 0.20, 5, 8)),
    **dict.fromkeys(("claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-opus-4-5"), (5, 25, 0.50, 6.25, 10)),
    **dict.fromkeys(("claude-sonnet-5-6", "claude-sonnet-5-5"), (2, 10, 0.10, 2.50, 4)),
    "claude-sonnet-5": (2, 10, 0.20, 2.50, 4),
    "claude-sonnet-4-6": (3, 15, 0.30, 3.75, 6),
    "claude-haiku-4-5": (1, 5, 0.10, 1.25, 2),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125, 0.20),
    "claude-haiku-5-5 (long prompts)": (0.50, 2.50, 0.05, 0.625, 1),
    "gpt-6.2-sol": (2, 10, 0.10, 2.50, 5),
    "gpt-6.2-sol (long prompts)": (4, 15, 0.20, 5, 10),
    "gpt-6.3-astra": (8, 40, 0.40, 10, 20),
    "gpt-6.3-astra (long prompts)": (16, 60, 0.80, 20, 40),
}
# a request with a longer prompt than this costs more, as a whole; its tokens are kept apart
LONG_OVER = {"claude-haiku-5-5": 100_000, "gpt-6.2-sol": 272_000, "gpt-6.3-astra": 272_000}
TOKENS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")      # in the order of a price

# how each figure of a row is added up
FIGURES = ("active", "model_s", "tool_s", "runs", "input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "capped", "left_out")
KEY = ("def", "day", "customer", "repo", "ticket", "tool", "role", "model")
SCHEMA = f"""
create table if not exists rows ({", ".join(KEY)}, {", ".join(n + " real not null default 0" for n in FIGURES)}, primary key ({", ".join(KEY)}));
create table if not exists spans (def, day, customer, a real, b real);
create index if not exists spans_day on spans (def, day, customer);
create table if not exists typed (def, day, customer, n integer, primary key (def, day, customer));
create table if not exists seen (def, k blob, primary key (def, k)) without rowid;
create table if not exists files (def, k blob, size integer, mtime real, pos integer, head blob, state text, primary key (def, k));
create table if not exists meta (k primary key, v);
"""

QUESTIONS_TO_YOU = ("AskUserQuestion", "ExitPlanMode", "request_user_input", "request_user_input_async")
WAITING_TOOLS = ("Agent", "Task", "TaskOutput", "sleep", "wait_agent")
MANAGERS = ("main session", "coordinator")       # whose first message is yours, and who work on many tickets
SETUP = ("session_context", "prompt_snapshot", "instructions")      # written when a request is set up

# a command at the start of a line or after ; & | ( or, in what Codex runs, after `cmd:`
_AT = r"""(?:^|[;&|(\n]\s*|\bcmd["']?\s*:\s*["'`]\s*)(?:\w+=\S+\s+)*(?:timeout\s+\S+\s+)?"""
WAITS = re.compile(_AT + r"(?:hc\s+wait\b|hc\s+run\b(?![^;&|\n]*--bg)|gh\s+(?:run\s+watch\b|pr\s+checks\b[^;&|\n]*--watch)|"
                         r"glab\s+ci\s+status\b[^;&|\n]*--live|codex\s+exec\b|claude\s+-p\b)")
LOOP = re.compile(_AT + r"(?:until|while)\b[^\n]*?(?:\n[^\n]*?){0,8}?\bsleep\s")
SLEEPS = re.compile(_AT + r"(?:do\s+|then\s+)?sleep\s+([0-9.]+)([smh]?)")
BRIEF = re.compile(r"\.agent-work/(?:tickets|archive)/([A-Za-z0-9][A-Za-z0-9._-]*)/")


def _hash(*parts):
    return hashlib.blake2b("\0".join(str(p) for p in parts).encode(), digest_size=12).digest()


def _at(stamp):
    try:
        return calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + stamp[19:].rstrip("Z"))
    except (TypeError, ValueError):
        return None


def _day(at):
    return time.strftime("%Y-%m-%d", time.localtime(at))


def _by_day(a, b):
    """The pieces of a to b, split at local midnight."""
    while a < b:
        t = time.localtime(a)
        end = min(b, time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 0, 0, 0, 0, 0, -1)))
        yield _day(a), a, end
        a = end


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def _model(name):
    """A model's name without the date of its snapshot."""
    return re.sub(r"-\d{8}$", "", name or "")


def _priced_as(model, figures, fast=False):
    """The name that the tokens of one request are kept under: it says what else decides their price."""
    name = _model(model)
    if fast:                     # its price is not in the table
        return name + " (fast)"
    prompt = sum(figures[n] for n in TOKENS if n != "output")
    return name + " (long prompts)" if prompt > LONG_OVER.get(name, float("inf")) else model


def price_of(row):
    """What the tokens of a row cost at list price; None when its model has no price."""
    if not any(row[n] for n in TOKENS):
        return 0.0
    price = PRICES.get(_model(row["model"]))
    return None if price is None else sum(row[n] * p for n, p in zip(TOKENS, price)) / 1e6


def how_waits(name, given):
    """What a tool call waits for: "skip" for you, another agent or a timer as a whole, else the seconds it sleeps."""
    if name in QUESTIONS_TO_YOU or name in WAITING_TOOLS:
        return "skip"
    command = given.get("command", "") if isinstance(given, dict) else given if isinstance(given, str) else ""
    if not isinstance(command, str) or not ("sleep" in command or "wait" in command or "watch" in command or "--live" in command
                                             or "hc " in command or "codex" in command or "claude" in command):
        return 0
    if WAITS.search(command) or LOOP.search(command):
        return "skip"
    return sum(float(n.rstrip(".") or 0) * {"m": 60, "h": 3600}.get(unit, 1) for n, unit in SLEEPS.findall(command) if n.count(".") < 2)


class Places:
    """(customer, repo, ticket) of a folder. A worktree belongs to its repo, wherever it lies."""

    def __init__(self, root, configs, customer_of):
        self.root, self.configs, self.customer_of = Path(root), configs, customer_of
        self.memo, self.known, self._repos = {}, {}, None

    def repos(self):
        if self._repos is None:
            self._repos = [d.parent for d in [*self.root.glob("*/.git"), *self.root.glob("*/*/.git")] if d.is_dir()]
        return self._repos

    def tickets(self, repo):
        """The tickets of the workspace around this folder: its own and those of the folders above it."""
        if repo not in self.known:
            found = set()
            for folder in (repo, *repo.parents):
                if folder == self.root.parent:
                    break
                for part in ("tickets", "archive"):
                    with contextlib.suppress(OSError):
                        found.update(e.name for e in os.scandir(folder / ".agent-work" / part) if e.is_dir())
            self.known[repo] = found
        return self.known[repo]

    def all_tickets(self):
        return set().union(*(self.tickets(r) for r in [self.root, *self.repos()]))

    def _main_of(self, folder):
        """The repo that a folder with a .git file is a worktree of."""
        try:
            line = (folder / ".git").read_text().strip()
        except (OSError, UnicodeError):
            return None
        where, found, _ = line.partition("/.git/worktrees/")
        return Path(where[len("gitdir: "):]) if found and where.startswith("gitdir: ") else None

    def _worktree(self, path):
        """(repo, name of the worktree) for a folder in a worktree, also one that is gone; else (None, "")."""
        parts = path.parts
        for i in range(len(parts) - 2, 0, -1):
            if parts[i] not in ("worktrees", ".worktrees") and not parts[i].endswith("-worktrees"):
                continue
            holder, name = Path(*parts[:i]), parts[i + 1]
            main = self._main_of(Path(*parts[:i + 2]))
            if main:
                return main, name
            if holder.name == ".claude":
                return holder.parent, name
            if (holder / ".git").is_dir():
                return holder, name
            # by its name, the repos of the same customer folder first; or the only repo there is
            near = [r for r in self.repos() if r.parent == holder]
            hits = [r for r in self.repos() if name == r.name or name.startswith(r.name + "-")]
            hits.sort(key=lambda r: (r.parent == holder, len(r.name)), reverse=True)
            if hits and (len(hits) == 1 or (hits[0].parent == holder, len(hits[0].name)) != (hits[1].parent == holder, len(hits[1].name))):
                return hits[0], name
            if len(near) == 1:
                return near[0], name
            return None, name
        return None, ""

    def __call__(self, cwd):
        if cwd not in self.memo:
            self.memo[cwd] = self._place(cwd)
        return self.memo[cwd]

    def _place(self, cwd):
        if not cwd:
            return "", "", ""
        path = Path(cwd)
        repo, worktree = self._worktree(path)
        inside = self.root in path.parents
        customer = self.customer_of(str(repo or path), self.configs, self.root)
        if not repo and inside:
            for folder in (path, *path.parents):
                if folder == self.root:
                    break
                if (folder / ".git").exists():
                    repo = self._main_of(folder) or folder
                    break
        if repo:
            name = repo.name
        elif inside:
            rel = path.relative_to(self.root).parts
            name = "(worktree)" if worktree else rel[1] if len(rel) > 1 and not rel[1].startswith(".") and not rel[1].endswith("worktrees") else "(workspace)"
        else:
            name = ""
        named = re.search(r"\.agent-work/(?:tickets|archive)/([^/]+)", cwd)
        ticket = named.group(1) if named else ""
        if not ticket and worktree and (repo or inside):
            rest = _slug(worktree[len(repo.name) + 1:] if repo and worktree.startswith(repo.name + "-") else worktree)
            hits = [t for t in self.tickets(repo or path) if _slug(t) and (rest == _slug(t) or len(_slug(t)) >= 5 and f"-{_slug(t)}-" in f"-{rest}-")]
            longest = [t for t in hits if len(t) == max(map(len, hits))]
            ticket = longest[0] if len(longest) == 1 else ""
        return customer, name, ticket


class Counter:
    """One count: what is new in the logs goes into the database, a file at a time."""

    def __init__(self, db, places, windows):
        self.db, self.places, self.windows = db, places, windows
        self.tickets = None
        self.clear()

    def clear(self):
        self.rows, self.spans, self.typed = {}, {}, {}

    # ----- what a step adds -----

    def new(self, *parts):
        return self.db.execute("insert or ignore into seen values (?, ?)", (DEFINITION, _hash(*parts))).rowcount == 1

    def add(self, st, at, place, model, **figures):
        customer, repo, ticket = place
        if not ticket and len(st["tickets"]) == 1:
            ticket = st["tickets"][0]
        row = self.rows.setdefault((DEFINITION, _day(at), customer, repo, ticket, st["tool"], st["role"], model or ""), dict.fromkeys(FIGURES, 0))
        for name, value in figures.items():
            row[name] += value
        if self.new("run", st["agent"], customer):
            row["runs"] += 1

    def work(self, st, a, b, place, model, kind, capped=False):
        """a to b was active: "model" or "tool" time."""
        for day, x, y in _by_day(a, b):
            self.add(st, x, place, model, active=y - x, **{kind + "_s": y - x}, capped=int(capped and y == b))
            self.spans.setdefault((day, place[0]), []).append((x, y))

    def brief(self, st, text):
        """The first message of an agent that another one sent: the ticket whose folder it names."""
        st["tickets"] = sorted(set(st["tickets"]) | set(BRIEF.findall(text)))

    def tool_step(self, st, a, b, place, model, waits, cwd_key):
        if waits == "skip":
            return
        capped = b - a - waits > TOOL_CAP
        if capped:
            end = a + TOOL_CAP
        else:
            a, end = min(b, a + waits), b
        parts = [(a, end)]
        for folder, asked, answered in self.windows:      # a prompt that the office saw, inside this step
            if folder == cwd_key and parts and parts[0][0] <= asked + 5 and parts[-1][1] >= answered - 5:
                parts = [(x, y) for p, q in parts for x, y in ((p, min(q, asked)), (max(p, answered), q)) if x < y]
        for i, (x, y) in enumerate(parts):
            self.work(st, x, y, place, model, "tool", capped and i == len(parts) - 1)

    # ----- the logs -----

    def claude(self, st, d):
        kind, at = d.get("type"), _at(d.get("timestamp"))
        if st["main"] and d.get("agentSetting"):
            st["role"] = d["agentSetting"]
        if at is None:
            return
        if kind == "system" and d.get("subtype") == "api_error":
            if st["t"] is not None:
                st["t"] = max(st["t"], at + float(d.get("retryInMs") or 0) / 1000)
            return
        if kind == "attachment":
            a = d.get("attachment") or {}
            if a.get("type") in SETUP:
                st["setup"] = at
            if a.get("type") == "queued_command" and st["main"] and (a.get("origin") or {}).get("kind") == "human" \
                    and not _text(a.get("prompt")).lstrip().startswith("<hc") and self.new("typed", a.get("source_uuid") or d.get("uuid") or at):
                self.count_typed(at, self.places(d.get("cwd")))
            return
        if kind not in ("user", "assistant"):
            return
        message = d.get("message") or {}
        content = message.get("content")
        blocks = content if isinstance(content, list) else []
        cwd = d.get("cwd") or ""
        place, last = self.places(cwd), st["t"]
        new = self.new("step", d.get("uuid") or (d.get("sessionId"), d.get("timestamp"), kind))
        results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
        if kind == "assistant":
            model, mid = message.get("model"), message.get("id")
            if model == "<synthetic>":          # the app's own words: a limit, or a session that broke off
                st.update(t=None, end=False)
                return
            if new and last is not None and not (st["end"] and mid != st["mid"]):
                start = max(last, st["setup"] or last)
                if at - start > MODEL_LIMIT:
                    self.add(st, at, place, model, left_out=1)
                elif at > start:
                    self.work(st, start, at, place, model, "model")
            for b in blocks:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    st["tools"][b.get("id")] = [how_waits(b.get("name"), b.get("input")), model]
            usage = message.get("usage")
            if usage and mid and self.new("message", mid):
                written = usage.get("cache_creation") or {}
                hour = written.get("ephemeral_1h_input_tokens") or 0
                used = {"input": usage.get("input_tokens") or 0, "output": usage.get("output_tokens") or 0,
                        "cache_read": usage.get("cache_read_input_tokens") or 0, "cache_write_1h": hour,
                        "cache_write_5m": written.get("ephemeral_5m_input_tokens", (usage.get("cache_creation_input_tokens") or 0) - hour)}
                self.add(st, at, place, _priced_as(model, used, usage.get("speed") == "fast"), **used)
            st.update(mid=mid, end=message.get("stop_reason") in ("end_turn", "stop_sequence", "refusal"), setup=None)
        elif results:
            waits, model = st["tools"].pop(results[0].get("tool_use_id"), [0, ""])
            by_hand = str((d.get("permissionDecision") or {}).get("source", "")).startswith("user") or d.get("toolDenialKind") == "user-rejected"
            if new and last is not None and at > last and not by_hand:
                self.tool_step(st, last, at, place, model, waits, _hash(cwd))
            st.update(mid=None, end=bool(d.get("toolEndsTurn")), setup=None)
        else:                                   # a message: what came before it was waiting
            text = _text(content)
            if not st["heard"]:
                if st["role"] not in MANAGERS or not st["main"]:
                    self.brief(st, text)
            if new and st["main"] and (d.get("origin") or {}).get("kind") == "human" and not text.lstrip().startswith("<hc") \
                    and (st["heard"] or st["role"] in MANAGERS):
                self.count_typed(at, place)
            # what the app itself puts in before the first message is not that message
            st.update(heard=st["heard"] or not d.get("isMeta"), mid=None, end=False, setup=None)
        st["t"] = at if st["t"] is None else max(at, st["t"])

    def codex(self, st, d):
        at, payload = _at(d.get("timestamp")), d.get("payload")
        if at is None or not isinstance(payload, dict):
            return
        kind, sub = d.get("type"), payload.get("type")
        if kind in ("session_meta", "turn_context"):
            if kind == "session_meta":
                st["agent"] = payload.get("session_id") or payload.get("id") or st["agent"]
            if payload.get("cwd"):
                st["place"], st["cwd"] = list(self.places(payload["cwd"])), _hash(payload["cwd"]).hex()
            if payload.get("model"):
                st["model"] = payload["model"]
            return
        place = tuple(st["place"])
        if kind == "token_usage_record":
            usage = payload.get("usage") or {}
            if self.new("message", payload.get("response_id") or (st["agent"], d.get("timestamp"))):
                cached, written = usage.get("cached_input_tokens") or 0, usage.get("cache_write_input_tokens") or 0
                used = {"input": max(0, (usage.get("input_tokens") or 0) - cached - written), "output": usage.get("output_tokens") or 0,
                        "cache_read": cached, "cache_write_5m": written, "cache_write_1h": 0}
                self.add(st, at, place, _priced_as(payload.get("model") or st["model"], used), **used)
            return
        if kind == "event_msg":
            if sub == "task_started":
                st["t"] = at
            elif sub in ("task_complete", "turn_aborted"):
                st["t"] = None
            return
        if kind != "response_item":
            return
        new = self.new("codex", st["agent"], sub, payload.get("call_id") or payload.get("id") or d.get("timestamp"))
        last = st["t"]
        if last is None:
            if sub == "message" and payload.get("role") == "user" and not st["heard"]:
                self.brief(st, _text(payload.get("content")))
            return
        if sub == "message" and payload.get("role") != "assistant":      # said to it during a turn
            if payload.get("role") == "user" and not st["heard"]:
                self.brief(st, _text(payload.get("content")))
        elif str(sub).endswith("_output"):
            waits = st["tools"].pop(payload.get("call_id"), 0)
            if new and at > last:
                self.tool_step(st, last, at, place, st["model"], waits, bytes.fromhex(st["cwd"]))
        elif sub in ("reasoning", "message", "function_call", "custom_tool_call"):
            st["heard"] = True
            if new and at - last > MODEL_LIMIT:
                self.add(st, at, place, st["model"], left_out=1)
            elif new and at > last:
                self.work(st, last, at, place, st["model"], "model")
            if sub.endswith("call"):
                given = payload.get("input") or payload.get("arguments")
                waits = how_waits(payload.get("name"), given)
                if payload.get("name") == "wait":           # for what the call before it started
                    waits = "skip" if st["waiting"] else 0
                else:
                    st["waiting"] = waits == "skip"
                st["tools"][payload.get("call_id")] = waits
        st["t"] = max(at, last)

    def count_typed(self, at, place):
        key = (_day(at), place[0])
        self.typed[key] = self.typed.get(key, 0) + 1

    # ----- writing -----

    def save(self, key, size, mtime, pos, head, state):
        db = self.db
        columns = KEY + FIGURES
        db.executemany(f"insert into rows ({', '.join(columns)}) values ({', '.join('?' * len(columns))}) on conflict ({', '.join(KEY)}) "
                       f"do update set {', '.join(f'{n} = {n} + excluded.{n}' for n in FIGURES)}",
                       [k + tuple(v[n] for n in FIGURES) for k, v in self.rows.items()])
        for (day, customer), found in self.spans.items():
            where = (DEFINITION, day, customer)
            found += db.execute("select a, b from spans where def = ? and day = ? and customer = ?", where).fetchall()
            merged = []
            for a, b in sorted(found):
                if merged and a <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], b)
                else:
                    merged.append([a, b])
            db.execute("delete from spans where def = ? and day = ? and customer = ?", where)
            db.executemany("insert into spans values (?, ?, ?, ?, ?)", [where + (a, b) for a, b in merged])
        db.executemany("insert into typed values (?, ?, ?, ?) on conflict (def, day, customer) do update set n = n + excluded.n",
                       [(DEFINITION, day, customer, n) for (day, customer), n in self.typed.items()])
        db.execute("insert or replace into files values (?, ?, ?, ?, ?, ?, ?)", (DEFINITION, key, size, mtime, pos, head, json.dumps(state)))

    def take_in(self, path, start, feed):
        """What is new in one log. start() gives the state of a log that was not read yet."""
        key = _hash("file", path)
        try:
            stat = path.stat()
            known = self.db.execute("select size, mtime, pos, head, state from files where def = ? and k = ?", (DEFINITION, key)).fetchone()
            if known and (known[0], known[1]) == (stat.st_size, stat.st_mtime):
                return 0
            fh = path.open("rb")
        except OSError:
            return 0
        with fh:
            pos, state = (known[2], json.loads(known[4])) if known else (0, start())
            if known and (stat.st_size < pos or _hash(fh.read(min(pos, 256))) != known[3]):
                pos, state = 0, start()           # written anew: read it all, what was counted stays counted once
            fh.seek(pos)
            read = pos
            self.clear()
            self.db.execute("begin immediate")
            try:
                for line in fh:
                    if not line.endswith(b"\n"):
                        break                     # still being written
                    pos += len(line)
                    try:
                        d = json.loads(line)
                        if isinstance(d, dict):
                            feed(state, d)
                    except (ValueError, AttributeError, TypeError, KeyError, RecursionError):
                        continue
                fh.seek(0)
                self.save(key, stat.st_size, stat.st_mtime, pos, _hash(fh.read(min(pos, 256))), state)
                self.db.execute("commit")
            except BaseException:
                self.db.execute("rollback")
                raise
        return pos - read


def _text(content):
    if isinstance(content, str):
        return content
    return " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict)) if isinstance(content, list) else ""


def _windows(path):
    """(folder, from, to) of the prompts that the office saw stop an agent. The folder as a hash, as the states keep it."""
    found = []
    try:
        lines = Path(path).read_text(errors="replace").splitlines() if path else []
    except OSError:
        return found
    for line in lines:
        try:
            q = json.loads(line)
            if q["kind"] == "blocked" and q["status"] in ("answered", "closed") and q["cwd"]:
                found.append((_hash(q["cwd"]), float(q["askedAt"]), float(q["answeredAt"])))
        except (ValueError, KeyError, TypeError):
            continue
    return found


def _open(store):
    return sqlite3.connect(Path(store) / "hours.db", timeout=60, isolation_level=None)


def count(store, root, configs, customer_of, claude, codex, questions=None, now=None, broken=()):
    """Takes in what is new. claude: the projects folder of Claude Code; codex: the sessions folder of Codex;
    questions: the office's questions.jsonl. broken: the customers whose settings cannot be read; with one of them,
    nothing is counted, as their time would go under another name. Returns how much was read, or None while another
    count is running."""
    now = time.time() if now is None else now
    store, claude = Path(store), Path(claude)
    old = os.umask(0o077)
    try:
        store.mkdir(parents=True, exist_ok=True)
        store.chmod(0o700)
        lock = os.open(store / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None
            with contextlib.closing(_open(store)) as db:
                db.execute("pragma journal_mode=wal")
                db.executescript(SCHEMA)
                (store / "hours.db").chmod(0o600)
                db.execute("insert or replace into meta values ('stopped', ?)", (json.dumps(list(broken)),))
                if broken:
                    return {"files": 0, "read": 0, "stopped": list(broken)}
                if not db.execute("select 1 from meta where k = ?", (f"whole_from {DEFINITION}",)).fetchone():
                    first = not db.execute("select 1 from meta where k like 'whole_from %'").fetchone()
                    db.execute("insert into meta values (?, ?)", (f"whole_from {DEFINITION}", "" if first else _day(now - KEPT_LOGS * 86400)))
                return _count(db, Places(root, configs, customer_of), claude, Path(codex), questions, now)
        finally:
            os.close(lock)
    finally:
        os.umask(old)


def _count(db, places, claude, codex, questions, now):
    counter = Counter(db, places, _windows(questions))
    done = {"files": 0, "read": 0}

    def take(path, start, feed):
        read = counter.take_in(path, start, feed)
        done["files"] += bool(read)
        done["read"] += read

    def state(**more):
        return {"t": None, "mid": None, "end": False, "setup": None, "tools": {}, "heard": False, "tickets": [], **more}
    # the sessions first: a forked agent carries a copy of its session's lines, and they are the session's
    for path in sorted(claude.glob("*/*.jsonl")):
        take(path, lambda: state(tool="Claude Code", role="main session", agent=path.stem, main=True), counter.claude)
    for path in sorted(claude.glob("*/*/subagents/**/*.jsonl")):
        def start():
            try:
                meta = json.loads(path.with_suffix(".meta.json").read_text())
            except (OSError, ValueError):
                meta = {}
            said = str(meta.get("description") or "")
            if counter.tickets is None:
                counter.tickets = places.all_tickets()
            named = [t for t in counter.tickets if len(t) >= 4 and re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", said)]
            return state(tool="Claude Code", role=str(meta.get("agentType") or "agent"), agent=path.stem, main=False, tickets=sorted(named))
        take(path, start, counter.claude)
    for path in sorted(codex.rglob("*.jsonl")):
        take(path, lambda: state(tool="Codex", role="codex", agent=path.stem, model="", place=["", "", ""], cwd="", waiting=False), counter.codex)
    db.execute("insert or replace into meta values ('counted', ?)", (now,))
    return done


# ----- what is shown -----

def _chosen(db):
    """{day: the definition whose figures count for it}: the newest that covers the day whole, else the oldest."""
    whole = {int(k.split()[1]): v for k, v in db.execute("select k, v from meta where k like 'whole_from %'")}
    days = {}
    for d, day in db.execute("select def, day from rows union select def, day from typed"):
        days.setdefault(day, []).append(d)
    return {day: max([d for d in found if day >= whole.get(d, "")] or [min(found)]) for day, found in days.items()}


def _read(store, month):
    """(rows as dicts, {(day, customer): [clock seconds, typed]}, all days, what is kept under meta) of a month."""
    if not (Path(store) / "hours.db").is_file():
        return [], {}, [], {}
    with contextlib.closing(_open(store)) as db:
        db.execute("begin")                  # one moment, while a count may be writing
        chosen = _chosen(db)
        mine = lambda d, day: day.startswith(month) and chosen.get(day) == d
        cursor = db.execute("select * from rows where day like ?", (month + "%",))
        names = [c[0] for c in cursor.description]
        rows = [r for r in (dict(zip(names, values)) for values in cursor) if mine(r["def"], r["day"])]
        days = {}
        for place, query in enumerate(("select def, day, customer, sum(b - a) from spans where day like ? group by def, day, customer",
                                       "select def, day, customer, n from typed where day like ?")):
            for d, day, customer, value in db.execute(query, (month + "%",)):
                if mine(d, day):
                    days.setdefault((day, customer), [0, 0])[place] = value
        return rows, days, sorted(chosen), dict(db.execute("select k, v from meta"))


def _add_cost(to, row):
    usd = price_of(row)
    if usd is None:
        if "unpriced" in to:
            to["unpriced"].add(row["model"] or "(unknown model)")
    else:
        to["cost"] += usd


def money(found):
    """The cost of a customer, agent or ticket, with the models that it lacks beside it."""
    sums = ["$" + format(found["cost"], ".2f")] if found["cost"] or not found["unpriced"] else []
    return " + ".join(sums + ([f"no price for {', '.join(found['unpriced'])}"] if found["unpriced"] else []))


def report(store, month):
    """The month per customer, the most active first, with its agents and tickets."""
    rows, days, all_days, meta = _read(store, month)
    customers = {}

    def customer(cid):
        return customers.setdefault(cid, {"customer": cid, "active": 0, "model": 0, "tool": 0, "clock": 0, "typed": 0, "cost": 0,
                                          "unpriced": set(), "capped": 0, "leftOut": 0, "agents": {}, "tickets": {}})
    for r in rows:
        c = customer(r["customer"])
        c["active"] += r["active"]
        c["model"] += r["model_s"]
        c["tool"] += r["tool_s"]
        c["capped"] += int(r["capped"])
        c["leftOut"] += int(r["left_out"])
        a = c["agents"].setdefault((r["role"], r["tool"]), {"role": r["role"], "tool": r["tool"], "active": 0, "runs": 0, "input": 0,
                                                            "output": 0, "cacheRead": 0, "cacheWrite": 0,
                                                            "cost": 0, "unpriced": set()})
        a["active"] += r["active"]
        a["runs"] += int(r["runs"])
        a["input"] += int(r["input"])
        a["output"] += int(r["output"])
        a["cacheRead"] += int(r["cache_read"])
        a["cacheWrite"] += int(r["cache_write_5m"] + r["cache_write_1h"])
        t = c["tickets"].setdefault((r["repo"], r["ticket"]), {"repo": r["repo"], "ticket": r["ticket"], "active": 0,
                                                              "cost": 0, "unpriced": set()})
        t["active"] += r["active"]
        for found in (c, a, t):
            _add_cost(found, r)
    for (day, cid), (clock, typed) in days.items():
        c = customer(cid)
        c["clock"] += clock
        c["typed"] += int(typed)
    for c in customers.values():
        c["agents"] = sorted(c["agents"].values(), key=lambda a: -a["active"])
        c["tickets"] = sorted(c["tickets"].values(), key=lambda t: -t["active"])
        for found in (c, *c["agents"], *c["tickets"]):
            found.update(cost=round(found["cost"], 6), unpriced=sorted(found["unpriced"]))
    return {"month": month, "months": sorted({d[:7] for d in all_days}, reverse=True), "from": all_days[0] if all_days else None,
            "counted": meta.get("counted"), "definition": DEFINITION, "stopped": json.loads(meta.get("stopped") or "[]"),
            "costNote": f"Cost: what the counted tokens, subagents included, would cost at API list prices of {PRICES_OF}; "
                        "not what the subscription costs.",
            "customers": sorted(customers.values(), key=lambda c: (-c["active"], c["customer"]))}


def csv_text(store, month, customer=None):
    """A row per day, customer, repo, ticket, tool, role and model; and a row per day and customer with what is only known
    for the whole day. The columns of the two do not overlap, so that every column can be added up."""
    rows, days, _, _ = _read(store, month)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    columns = ("active_seconds", "model_seconds", "tool_seconds", "runs", "input_tokens", "output_tokens", "cache_read_tokens",
               "cache_write_5m_tokens", "cache_write_1h_tokens", "capped_steps", "left_out_steps")
    writer.writerow(("day", "customer", "repo", "ticket", "tool", "role", "model", *columns,
                     "clock_seconds", "messages_typed", "cost_usd", "definition"))
    # a name that a spreadsheet would run as a formula stays a name
    safe = lambda text: "'" + text if text[:1] in ("=", "+", "-", "@") else text
    wanted = lambda cid: customer is None or cid == customer

    def cost(row):
        usd = price_of(row)
        return f"no price for {row['model'] or '(unknown model)'}" if usd is None else round(usd, 6)
    for r in sorted(rows, key=lambda r: tuple(str(r[k]) for k in KEY[1:])):
        if wanted(r["customer"]):
            writer.writerow((r["day"], safe(r["customer"] or "no customer"), safe(r["repo"]), safe(r["ticket"]), r["tool"], safe(r["role"]),
                             safe(r["model"]), *(round(r[n], 1) if n in ("active", "model_s", "tool_s") else int(r[n]) for n in FIGURES),
                             "", "", cost(r), r["def"]))
    chosen = {r["day"]: r["def"] for r in rows}
    for (day, cid), (clock, typed) in sorted(days.items()):
        if wanted(cid):
            writer.writerow((day, safe(cid or "no customer"), "", "", "", "(day)", "", *[""] * len(FIGURES), round(clock, 1), int(typed),
                             "", chosen.get(day, DEFINITION)))
    return out.getvalue()
