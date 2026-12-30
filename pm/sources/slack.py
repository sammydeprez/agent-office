"""Slack, through Composio: every message in my own conversations, found with Slack's search per day.

Reading each conversation on its own takes over an hour a day because of Slack's limits. The search
returns the whole workspace, so the query leaves out busy channels that are not mine.

When the time is up, the days that are complete are returned and the next run goes on after them. Meta
"incomplete" then says so, and also how many messages could not be read. When not even one day is complete,
nothing is returned, but the channels to leave out are kept, so that the next run gets further.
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
STARTS = 5                  # times a day that the pages can hold starts over because channels can be left out
SHIFTS = 2                  # times a day starts over because a message was deleted meanwhile
MENTIONS = 20               # different people in one message; with more of them nobody is looked up for it
RESERVE = 180               # seconds to finish a day in: enough for one call that is slow or limited
CHANNEL, NAME = re.compile(r"[CDG][A-Z0-9]{1,30}"), re.compile(r"[a-z0-9_-]{1,80}")
TS, USER = re.compile(r"[0-9]{1,12}\.[0-9]{1,6}"), re.compile(r"[UW][A-Z0-9]{1,30}")


class _TimeUp(SourceError):
    pass


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("Slack"):
        since, left_out, busy = _position(position, now)
        slack = _Slack(customer)
        slack.check_login()
        channels = slack.conversations()
        slack.busy = busy
        for cid, name in left_out.items():
            slack.leave_out(cid, name)
        # Slack ends a day at another hour than this computer, so late messages are filed under tomorrow
        day, last = date.fromtimestamp(since), date.fromtimestamp(now) + timedelta(days=1)
        records, done, unread, hidden = [], None, [], 0
        try:
            while day <= last:          # everything a day needs is asked for before the next one starts
                slack.read_day(day)
                slack.read_older_threads()
                records, done, unread, hidden = slack.records(), day, list(slack.unread.values()), slack.hidden
                slack.first_day = False
                day += timedelta(days=1)
        except _TimeUp as e:
            if done is None:
                slack.prefer_busy(slack.others)
                e.position = slack.position(since)
                raise
        # the next run reads the last day again: Slack can find a message some time after it was sent
        following, missing = now - DAY, []
        if done < last:
            following = min(following, datetime.combine(done + timedelta(days=1), datetime.min.time()).timestamp())
            missing.append("Slack is read up to %d %s, the rest follows at the next check" % (done.day, done.strftime("%B")))
        if hidden:
            missing.append("Slack counts %d message%s that it does not show" % (hidden, "" if hidden == 1 else "s"))
        count = sum(n for n, _ in unread)
        if count:
            missing.append("%s%d Slack message%s could not be read" % (
                "" if all(exact for _, exact in unread) else "At least ", count, "" if count == 1 else "s"))
        meta = {"slack_channels": channels, **({"incomplete": ". ".join(missing)} if missing else {})}
        return records, slack.position(following), meta


def _position(position, now):
    """(read from when, the channels the last run left out, how many messages those had in a day)"""
    try:
        last = json.loads(position)
        if float(last["from"]) > now:       # the clock was wrong: nobody knows what was read
            return now - FIRST, {}, {}
        # half of it each run, so that a channel that went quiet gives up its place
        busy = {cid: int(count) // 2 for cid, count in (last.get("busy") or {}).items()}
        return float(last["from"]), dict(last.get("left_out") or {}), busy
    except (ValueError, TypeError, KeyError, AttributeError):
        return now - FIRST, {}, {}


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
        self.key = config.secret(customer["id"], config.SECRETS["slack"])
        self.deadline = monotonic() + LIMIT
        self.mine, self.my_names = set(), {}        # ids, name -> the ids that have it
        self.left_out, self.busy = {}, {}           # id -> name, id -> the most messages seen in a day
        self.others = Counter()     # (channel, name) -> messages that are not mine, in the reading that goes on
        self.found = {}         # (channel, ts) -> message, of my conversations that are switched on
        self.unread = {}        # day or older thread -> (how many messages could not be read, whether that is all)
        self.hidden = 0         # messages that Slack counts and does not show
        self.fetched = set()    # older threads
        self.users = {}         # id -> (name, whether it is a bot); no name when Slack does not know him
        self.renamed = set()    # channels that got another name in left_out on the day that is read
        self.first_day = True   # no day is complete yet: when the time runs out now, the next run starts here again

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

    def time_left(self):
        return self.deadline - monotonic()

    def check_time(self, more):
        if more >= self.time_left():
            raise _TimeUp("took longer than %d minutes, so no message was saved" % (LIMIT // 60))

    def pages(self, tool, arguments, name):
        """All pages of a list, one by one. AnswerTooBig when even one row is too much."""
        cursor, seen, size = None, set(), 100
        while True:
            try:
                data = self.call(tool, {**arguments, "limit": size, **({"cursor": cursor} if cursor else {})})
            except AnswerTooBig:
                if size == 1:
                    raise
                size //= 2
                continue
            yield data[name]
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                if data.get("has_more"):
                    raise SourceError("did not say which page comes next")
                return
            if cursor in seen:
                raise SourceError("gave the same page twice")
            seen.add(cursor)

    # --- who and where

    def check_login(self):
        """In another workspace nobody has my id."""
        try:
            self.user(self.me, ask=True)
        except (NotThere, AnswerTooBig):
            raise SourceError("does not know me.slack of customer.json: is sources.slack.account the right one?") from None

    def user(self, uid, ask=False):
        """(name or "", whether it is a bot). Someone Slack does not know is a person: rather too much than lost."""
        if uid not in self.users:
            try:
                user = self.call("SLACK_RETRIEVE_DETAILED_USER_INFORMATION", {"user": uid})["user"]
                if user["id"] != uid:
                    raise ValueError("another user")
            except (NotThere, AnswerTooBig):
                if ask:
                    raise
                user = {}
            profile = user.get("profile") or {}
            name = user.get("real_name") or profile.get("real_name") or user.get("name") or ""
            self.users[uid] = name, bool(user.get("is_bot")) or uid == "USLACKBOT"
        return self.users[uid]

    def conversations(self):
        """Read which conversations are mine, archived ones too: someone can have asked something just before.
        Returns the channels for the page, without the archived ones."""
        channels = []
        for types in ("public_channel,private_channel", "im,mpim"):
            try:
                found = [c for page in self.pages("SLACK_LIST_CONVERSATIONS", {"types": types, "exclude_archived": False},
                                                  "channels") for c in page]
            except AnswerTooBig:
                raise SourceError("has a conversation that is too big to read through Composio") from None
            for c in found:
                self.mine.add(_checked(CHANNEL, c["id"]))
                if not _is_chat(c):
                    self.my_names.setdefault(c["name"], set()).add(c["id"])
                    if not c.get("is_archived"):
                        channels.append({"id": c["id"], "name": c["name"]})
        return sorted(channels, key=lambda c: c["name"])

    def leave_out(self, cid, name):
        """Leave a channel out of the search from now on. False when that is not possible or all places are taken."""
        if len(self.left_out) >= LEFT_OUT or not self.can_leave_out(cid, name):
            return False
        self.left_out[cid] = name
        return True

    def can_leave_out(self, cid, name):
        """Not when it is mine and switched on, when another one of mine has the same name, or when the name
        could change the query."""
        return cid not in self.left_out and (cid not in self.mine or cid in self.off) and isinstance(name, str) \
            and bool(NAME.fullmatch(name)) and not self.my_names.get(name, set()) - {cid}

    def prefer_busy(self, others):
        """When all places are taken, the busiest channels get them. True when that changed something."""
        changed = False
        for (cid, name), count in others.most_common() if len(self.left_out) >= LEFT_OUT else ():
            if self.can_leave_out(cid, name):
                least = min(self.left_out, key=lambda c: self.busy.get(c, 0))
                if count <= self.busy.get(least, 0):
                    break
                del self.left_out[least]
                self.left_out[cid], changed = name, True
        return changed

    def position(self, since):
        busy = {cid: self.busy.get(cid, 0) for cid in self.left_out}
        return json.dumps({"from": since, "left_out": self.left_out, "busy": busy})

    # --- messages

    def read_day(self, day):
        """Remember all messages of a day, and count what could not be read: the last pages of a very busy day,
        a message that is too big. It starts over only when there is time for that, and for channels to leave out
        only when that saves at least half of what is left to read, or gets a day that is too long within the pages."""
        starts, shifts, better, self.renamed = 0, 0, False, set()
        reach = 2 * PAGE * PAGES            # messages that the pages hold, from both ends
        while True:
            seen, total, skipped, moved, hidden, far, near, again = set(), None, 0, 0, 0, 0, 0, False
            others = self.others = Counter()
            out, before = dict(self.left_out), self.time_left()

            def enough():               # for all pages, at the speed of this reading
                pages = min(total, reach) / max(1, len(seen))
                return self.time_left() > 1.2 * pages * (before - self.time_left()) + RESERVE

            def shorter():              # as far as what was seen says something about the rest
                gone = sum(n for (cid, name), n in others.items() if self.left_out.get(cid) == name != out.get(cid))
                rest = total * (1 - gone / max(1, len(seen)))
                return gone and (2 * rest < total - len(seen) or rest <= reach < total)
            # one query for the whole reading, also when a channel is left out meanwhile: its pages would shift
            query = " ".join(["on:%s" % day] + ["-in:#" + name for name in out.values()])
            for order in ("asc", "desc"):           # from the other end as well when the pages run out
                start, size = 0, PAGE               # start is always a whole number of pages
                while not again and start // size < PAGES and (total is None or start < total - near and len(seen) < total):
                    try:
                        got = self.call("SLACK_SEARCH_MESSAGES", {"query": query, "count": size, "page": start // size + 1,
                                                                  "sort": "timestamp", "sort_dir": order})["messages"]
                    except AnswerTooBig:
                        if size > 1 and start // (size // 2) < PAGES:
                            size //= 2
                            continue
                        skipped += size         # one message, or a few that no smaller page can reach from this end
                        far = far or (start if size > 1 else 0)
                    else:
                        if type(got["total"]) is not int:
                            raise ValueError("not a number")
                        fewer = 0 if total is None else max(0, total - got["total"])
                        moved, total = moved + fewer, got["total"]
                        hidden += max(0, min(size, total - start) - len(got["matches"]))
                        self.keep(got["matches"], seen, others)
                        if fewer and shifts < SHIFTS and enough():      # one was deleted, and the rest moved up
                            shifts, again = shifts + 1, True
                    start += size
                    # a day that is too long may start over more often: each time takes a channel that was not left out yet
                    if start % PAGE == 0 and total is not None and (starts < STARTS or total > reach) and shorter():
                        # after the first page it costs hardly more than going on
                        if order == "asc" and start == PAGE or enough():
                            starts, again = starts + 1, True
                    while size < PAGE and start % (size * 2) == 0:
                        size *= 2
                if again or total is None or start >= total and not (far and enough()):
                    break
                near = far                      # what comes before those few is read
            if again:
                continue
            unread = skipped if total is None else max(0, total - len(seen)) + moved
            # once more, when some were out of reach and other or busier channels can be left out
            changed = self.prefer_busy(others) or self.left_out != out
            if changed and unread and (far or start // size >= PAGES) and not better and enough():
                better = True
                continue
            hidden = min(hidden, max(0, unread - skipped - moved))
            self.hidden += hidden
            self.unread[day] = unread - hidden, total is not None
            return

    def keep(self, matches, seen, others):
        """Remember the messages that are mine to read, and leave out the other channels from the next query on.
        seen: what this query gave; others: messages per channel."""
        page = Counter()
        for match in matches:
            channel, link = match["channel"], urllib.parse.urlsplit(match["permalink"])
            if (link.scheme, link.netloc.lower()) != ("https", self.home.netloc.lower()):
                raise SourceError("gave a message of another workspace than sources.slack.workspace_url: is "
                                  "sources.slack.account the right one?")
            cid, chat, ts = _checked(CHANNEL, channel["id"]), _is_chat(channel), _checked(TS, match["ts"])
            if (cid, ts) in seen:
                continue
            seen.add((cid, ts))
            if (cid in self.mine or chat) and cid not in self.off:
                thread = urllib.parse.parse_qs(link.query).get("thread_ts", [""])[0]
                self.add(cid, chat, {**match, "thread_ts": thread})
            elif not chat:
                page[cid, channel.get("name")] += 1
        others.update(page)
        for (cid, _), count in others.items():
            self.busy[cid] = max(count, self.busy.get(cid, 0))
        for cid, name in page:      # once a day: Slack could give both names
            if cid not in self.renamed and self.left_out.get(cid, name) != name:
                self.renamed.add(cid)
                del self.left_out[cid]          # leave_out decides about the new name
        for (cid, name), _ in page.most_common():
            self.leave_out(cid, name)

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
        for cid, thread in sorted(self.answered() - set(self.found) - self.fetched):
            self.fetched.add((cid, thread))
            chat = any(m["chat"] for (c, _), m in self.found.items() if c == cid)
            try:
                for page in self.pages("SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION", {"channel": cid, "ts": thread}, "messages"):
                    for m in page:
                        self.add_older(cid, chat, thread, m)
            except NotThere:
                pass                                    # deleted
            except AnswerTooBig:
                self.unread[cid, thread] = 1, False     # and what comes after it: nobody says how many those are

    def add_older(self, cid, chat, thread, message):
        ts = _checked(TS, message["ts"])
        if (cid, ts) not in self.found:
            link = "https://%s/archives/%s/p%s?thread_ts=%s&cid=%s" % (self.home.netloc, cid, ts.replace(".", ""), thread, cid)
            self.add(cid, chat, {**message, "thread_ts": thread, "permalink": link})

    def records(self):
        answered, threads = self.answered(), {(cid, m["thread"]) for (cid, _), m in self.found.items()}
        records = []
        for m in self.found.values():
            self.is_bot(m)                      # the authors first: the names in texts can do without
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
                "author": USER.fullmatch(m["user"]) and self.user(m["user"])[0] or m["name"] or m["user"],
                "mine": m["user"] == self.me, "ts": float(ts), "link": m["link"],
                "text": self.plain(m["text"]) or "(a message without text)", "data": {}})
        return records

    def plain(self, text):
        """Slack's own markup as normal text."""
        many = len(set(re.findall(r"<@([^<>|]*)[|>]", text))) > MENTIONS
        text = re.sub(r"<([^<>]*)>", lambda m: self.readable(*m.group(1).partition("|")[::2], many), text)
        return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").strip()

    def mentioned(self, uid):
        """The name of someone in a text, or "" when Slack does not know him. Also "" when the time is almost
        up on the first day of a run: without that day every next run would stop here as well."""
        if not USER.fullmatch(uid) or uid not in self.users and self.first_day and self.time_left() < RESERVE:
            return ""
        return self.user(uid)[0]

    def readable(self, what, label, many):
        if what == "@" + self.me:           # with the id, so that the PM sees that it is the user
            return "@%s (%s)" % (self.user(self.me)[0], self.me)
        if what.startswith("@"):            # not the label first: Slack does not always give one
            return "@" + (not many and (self.mentioned(what[1:]) or label) or what[1:]).lstrip("@")
        if what.startswith("#"):
            return "#" + (label or what[1:])
        if what.startswith("!"):            # <!here>, <!subteam^S1|@shop>, <!date^...|tomorrow>
            return label or "@" + what[1:].split("^")[-1]
        return label or what
