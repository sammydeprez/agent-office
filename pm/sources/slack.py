"""Slack, through Composio: every message in my own conversations, found with Slack's search per day.

Reading each conversation on its own takes over an hour a day because of Slack's limits. The search
returns the whole workspace, so the query leaves out busy channels that are not mine.

When the time is up, the days that are complete are returned and the next run goes on after them. Meta
"incomplete" then says so, and also names messages that were too big to read.
"""
import json
import re
import urllib.parse
from collections import Counter
from datetime import date, datetime, timedelta
from time import monotonic, sleep

from pm import config
from pm.http import AnswerTooBig, NoAnswer, NotThere, SourceError, composio
from pm.sources import my_id, reading, setting

DAY = 86400
FIRST = 14 * DAY            # how far back the first run looks
LIMIT = 22 * 60             # seconds for all of Slack: a run has 30 minutes, and the PM needs some of them
TRIES, WAIT = 3, 35         # when Slack limits the requests
PAGE = 16                   # messages; Composio cuts off the answer to a much bigger page
PAGES = 100                 # Slack's search gives no page after this one
LEFT_OUT = 30               # channels in one query
CHANNEL, NAME = re.compile(r"[CDG][A-Z0-9]{1,30}"), re.compile(r"[a-z0-9_-]{1,80}")
TS, USER = re.compile(r"[0-9]{1,12}\.[0-9]{1,6}"), re.compile(r"[UW][A-Z0-9]{1,30}")


class _TimeUp(SourceError):
    pass


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("Slack"):
        since, left_out = _position(position, now)
        slack = _Slack(customer)
        slack.check_login()
        channels = slack.conversations()
        for cid, name in left_out.items():
            slack.leave_out(cid, name)
        # Slack ends a day at another hour than this computer, so late messages are filed under tomorrow
        day, last = date.fromtimestamp(since), date.fromtimestamp(now) + timedelta(days=1)
        records, done, too_big = [], None, 0
        try:
            while day <= last:          # everything a day needs is asked for before the next one starts
                slack.read_day(day)
                slack.read_older_threads()
                records, done, too_big = slack.records(), day, sum(slack.too_big.values())
                day += timedelta(days=1)
        except _TimeUp:
            if done is None:
                raise
        # the next run reads the last day again: Slack can find a message some time after it was sent
        following, missing = now - DAY, []
        if done < last:
            following = min(following, datetime.combine(done + timedelta(days=1), datetime.min.time()).timestamp())
            missing.append("Slack is read up to %d %s, the rest follows at the next check" % (done.day, done.strftime("%B")))
        if too_big:
            missing.append("%d Slack message%s too big to read" % (too_big, " was" if too_big == 1 else "s were"))
        meta = {"slack_channels": channels, **({"incomplete": ". ".join(missing)} if missing else {})}
        return records, json.dumps({"from": following, "left_out": slack.left_out}), meta


def _position(position, now):
    """(read from when, the channels the last run left out)"""
    try:
        last = json.loads(position)
        return float(last["from"]), dict(last.get("left_out") or {})
    except (ValueError, TypeError, KeyError):
        return now - FIRST, {}


def _list(customer, key):
    value = customer["sources"]["slack"].get(key, [])
    if not isinstance(value, list):
        raise SourceError("needs sources.slack.%s in customer.json: it must be a list" % key)
    return value


def _checked(pattern, value):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("not an id")
    return value


def _is_chat(channel):
    """A direct message or group chat. Slack shows nobody those of others, so it is always mine."""
    return bool(channel.get("is_im") or channel.get("is_mpim") or channel["id"].startswith("D"))


class _Slack:
    def __init__(self, customer):
        self.account = setting(customer, "slack", "account")
        self.home = urllib.parse.urlsplit(setting(customer, "slack", "workspace_url"))
        if self.home.scheme != "https" or not self.home.netloc:
            raise SourceError("needs sources.slack.workspace_url in customer.json to start with https://")
        self.me = my_id(customer, "slack")
        self.off, self.skip = _list(customer, "off"), _list(customer, "skip_users")
        self.key = config.secret(customer["id"], "composio")
        self.deadline = monotonic() + LIMIT
        self.mine, self.my_names, self.left_out = set(), set(), {}      # ids, names, id -> name
        self.found = {}         # (channel, ts) -> message, of my conversations that are switched on
        self.too_big = {}       # day or older thread -> how many messages of it could not be read
        self.gone = set()       # older threads that cannot be read
        self.users = {}         # id -> (name, whether it is a bot)

    def call(self, tool, arguments):
        left, again = TRIES, True
        while True:
            self.check_time(0)
            try:
                return composio(tool, arguments, self.account, self.key)
            except NoAnswer:
                if not again:
                    raise
                again = False
                continue
            except SourceError as e:
                if e.status != 429:
                    raise
            left -= 1
            if not left:
                raise SourceError("is limiting requests, also after %d tries" % TRIES, 429)
            self.check_time(WAIT)
            sleep(WAIT)

    def check_time(self, more):
        if monotonic() + more >= self.deadline:
            raise _TimeUp("took longer than %d minutes, so nothing was saved" % (LIMIT // 60))

    def pages(self, tool, arguments, name):
        """Everything in all pages of a list. AnswerTooBig when even one row is too much."""
        found, cursor, seen, size = [], None, set(), 100
        while True:
            try:
                data = self.call(tool, {**arguments, "limit": size, **({"cursor": cursor} if cursor else {})})
            except AnswerTooBig:
                if size == 1:
                    raise
                size //= 2
                continue
            found += data[name]
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                if data.get("has_more"):
                    raise SourceError("did not say which page comes next")
                return found
            if cursor in seen:
                raise SourceError("gave the same page twice")
            seen.add(cursor)

    # --- who and where

    def check_login(self):
        """In another workspace nobody has my id."""
        try:
            self.user(self.me, ask=True)
        except NotThere:
            raise SourceError("does not know me.slack of customer.json: is sources.slack.account the right one?") from None

    def user(self, uid, ask=False):
        """(name, whether it is a bot). Someone Slack does not know is a person: rather too much than lost."""
        if uid not in self.users:
            try:
                user = self.call("SLACK_RETRIEVE_DETAILED_USER_INFORMATION", {"user": uid})["user"]
                if user["id"] != uid:
                    raise ValueError("another user")
            except AnswerTooBig:
                raise SourceError("has a user that is too big to read through Composio") from None
            except NotThere:
                if ask:
                    raise
                user = {}
            profile = user.get("profile") or {}
            name = user.get("real_name") or profile.get("real_name") or user.get("name") or uid
            self.users[uid] = name, bool(user.get("is_bot")) or uid == "USLACKBOT"
        return self.users[uid]

    def conversations(self):
        """Read which conversations are mine. Returns the channels among them for the page."""
        channels = []
        for types in ("public_channel,private_channel", "im,mpim"):
            try:
                found = self.pages("SLACK_LIST_CONVERSATIONS", {"types": types, "exclude_archived": True}, "channels")
            except AnswerTooBig:
                raise SourceError("has a conversation that is too big to read through Composio") from None
            for c in found:
                self.mine.add(_checked(CHANNEL, c["id"]))
                if not _is_chat(c):
                    self.my_names.add(c["name"])
                    channels.append({"id": c["id"], "name": c["name"]})
        return sorted(channels, key=lambda c: c["name"])

    def leave_out(self, cid, name):
        """Leave a channel out of the search from now on. False when that is not possible: it is mine, one
        of mine has the same name, the name could change the query, or there are too many."""
        if len(self.left_out) >= LEFT_OUT or cid in self.left_out or cid in self.mine or name in self.my_names \
                or not isinstance(name, str) or not NAME.fullmatch(name):
            return False
        self.left_out[cid] = name
        return True

    # --- messages

    def read_day(self, day):
        start, size, total = 0, PAGE, None      # start is always a whole number of pages
        self.too_big[day] = 0
        while total is None or start < total:
            if start // size >= PAGES:
                raise SourceError("has too many messages on %s to read them all" % day)
            query = " ".join(["on:%s" % day] + ["-in:#" + name for name in self.left_out.values()])
            try:
                got = self.call("SLACK_SEARCH_MESSAGES", {"query": query, "count": size, "page": start // size + 1,
                                                          "sort": "timestamp", "sort_dir": "asc"})["messages"]
            except AnswerTooBig:
                if size > 1 and start // (size // 2) < PAGES:
                    size //= 2
                    continue
                # one message, or a few that no smaller page can reach: go on after them
                self.too_big[day] += size if total is None else min(size, total - start)
            else:
                others = Counter()
                for match in got["matches"]:
                    self.keep(match, others)
                if any([self.leave_out(cid, name) for (cid, name), _ in others.most_common()]):
                    start, size, total = 0, PAGE, None      # the pages of the new query are other ones
                    self.too_big[day] = 0
                    continue
                total = got["total"]
                if not got["matches"] and start < total:
                    raise SourceError("did not give all messages of %s" % day)
            start += size
            while size < PAGE and start % (size * 2) == 0:
                size *= 2

    def keep(self, match, others):
        """Remember a message when it is mine to read, else count its channel in others."""
        channel, link = match["channel"], urllib.parse.urlsplit(match["permalink"])
        if (link.scheme, link.netloc.lower()) != ("https", self.home.netloc.lower()):
            raise SourceError("gave a message of another workspace than sources.slack.workspace_url: is "
                              "sources.slack.account the right one?")
        cid, chat = _checked(CHANNEL, channel["id"]), _is_chat(channel)
        if cid not in self.mine and not chat:
            others[cid, channel.get("name")] += 1
        elif cid not in self.off:
            thread = urllib.parse.parse_qs(link.query).get("thread_ts", [""])[0]
            self.add(cid, chat, {**match, "thread_ts": thread})

    def add(self, cid, chat, message):
        ts, thread = _checked(TS, message["ts"]), message.get("thread_ts")
        self.found[cid, ts] = {
            "chat": chat, "thread": _checked(TS, thread) if thread else "", "user": message.get("user") or "",
            "name": message.get("username") or "", "text": message.get("text") or "", "link": message.get("permalink")}

    def is_bot(self, message):
        """By its user and not by bot_id: what I send with an app has a bot_id too."""
        user = message["user"]
        return not USER.fullmatch(user) or self.user(user)[1]

    def answered(self):
        """The threads in which a person replied."""
        return {(cid, m["thread"]) for (cid, ts), m in self.found.items()
                if m["thread"] not in ("", ts) and m["user"] not in self.skip and not self.is_bot(m)}

    def read_older_threads(self):
        """A reply can be to a question from before the first day. Without it nobody knows what it is about."""
        for cid, thread in sorted(self.answered() - set(self.found) - self.gone):
            chat = any(m["chat"] for (c, _), m in self.found.items() if c == cid)
            try:
                messages = self.pages("SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION", {"channel": cid, "ts": thread}, "messages")
            except (NotThere, AnswerTooBig) as e:       # its first message was deleted, or one is too big
                self.gone.add((cid, thread))
                self.too_big[cid, thread] = int(isinstance(e, AnswerTooBig))
                continue
            for m in messages:
                if (cid, _checked(TS, m["ts"])) not in self.found:
                    self.add(cid, chat, {**m, "thread_ts": thread, "permalink": "https://%s/archives/%s/p%s?thread_ts=%s&cid=%s" % (
                        self.home.netloc, cid, m["ts"].replace(".", ""), thread, cid)})

    def records(self):
        answered, threads = self.answered(), {(cid, m["thread"]) for (cid, _), m in self.found.items()}
        records = []
        for (cid, ts), m in self.found.items():
            if m["user"] in self.skip:
                continue
            thread = m["thread"] or (ts if (cid, ts) in threads else "")
            if self.is_bot(m) and (cid, thread) not in answered and not re.search(r"<@%s[|>]" % re.escape(self.me), m["text"]):
                continue
            # in a chat the next message is the answer; in a channel it can be about anything
            where = "%s:%s" % (cid, thread or ts) if thread or not m["chat"] else cid
            records.append({
                "source": "slack", "key": "%s:%s" % (cid, ts), "thread": where, "kind": "message",
                "author": self.user(m["user"])[0] if USER.fullmatch(m["user"]) else m["name"],
                "mine": m["user"] == self.me, "ts": float(ts), "link": m["link"],
                "text": self.plain(m["text"]) or "(a message without text)", "data": {}})
        return records

    def plain(self, text):
        """Slack's own markup as normal text."""
        text = re.sub(r"<([^<>]*)>", lambda m: self.readable(*m.group(1).partition("|")[::2]), text)
        return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").strip()

    def readable(self, what, label):
        if what == "@" + self.me:           # with the id, so that the PM sees that it is the user
            return "@%s (%s)" % (self.user(self.me)[0], self.me)
        if what.startswith("@"):
            return "@" + (label or (self.user(what[1:])[0] if USER.fullmatch(what[1:]) else what[1:])).lstrip("@")
        if what.startswith("#"):
            return "#" + (label or what[1:])
        if what.startswith("!"):            # <!here>, <!subteam^S1|@shop>, <!date^...|tomorrow>
            return label or "@" + what[1:].split("^")[-1]
        return label or what
