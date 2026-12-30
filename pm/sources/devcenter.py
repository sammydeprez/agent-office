"""Dev Center: the open items I have as assignee or tester, those I created, what waits on me there, and the new
comments on them. The descriptions are not read.

A ticket has the key "#<number>" and the thread "<number>/<id>": the service finds an item by its id only.
"""
import json
import re
import time

from pm import devcenter
from pm.http import NotThere, SourceError
from pm.sources import my_id, reading, setting, stamp

DAY = 86400
FIRST = 14 * DAY            # how far back the first run looks for comments
OVERLAP = 3600
PAGE = 200                  # items in one answer, and ids in one question
PAGES, SCAN = 50, 120       # pages and seconds that one run spends on looking for items that I created
OPEN = {"backlog": "new", "in-progress": "indeterminate", "testing": "indeterminate"}       # status -> category in rules.py
THREAD = re.compile(r"([0-9]{1,10})/(%s)" % devcenter.GUID)
MENTION = re.compile(r"@[<\[({]?(%s)[>\])}]?" % devcenter.GUID)
INCOMPLETE = "Items that you created long ago can be missing. The next check goes on with them"
UNSURE = "Dev Center could not say for every item whether it waits on you. What was known stays, and the next check asks again"
# what is said when Dev Center gives no reason
WHY = {"manual": "a person has to do this", "missing-access": "this needs access that you may have", "failed": "a check failed"}


def collect(customer: dict, position: str, now: float, known: tuple = ()) -> tuple:
    with reading("Dev Center"):
        center = _Center(customer)
        was = _position(position)
        since = was.get("at", 0) - OVERLAP
        if not 0 < since <= now - OVERLAP:      # the first run, or the clock was wrong
            since = now - FIRST
        items = {}
        for status in OPEN:
            for item in center.mine(status):
                items[center.thread(item)] = item
            # nobody has these, and Dev Center says that I am one of those who can act
            for item in center.pages({"myAreas": True, "status": status}):
                if center.acts(item):
                    items[center.thread(item)] = item
        found, board = center.board(was)
        items.update((center.thread(item), item) for item in found)
        his, waited = was.get("his", ()), was.get("waits", ())
        follow = [t for t in dict.fromkeys((*his, *waited, *known)) if THREAD.fullmatch(t) and t not in items]
        there = center.by_id(follow)
        items.update(there)
        # what waited on me and does not any more is asked once more: the service can fail to work that out,
        # and then answers as if nothing waits
        items.update(center.by_id([t for t in waited if t in items and not center.off.get(t)]))
        records = [center.archived(t, now) for t in follow if t not in there]
        for thread, item in items.items():
            # one that was not mine in the last run: nobody has read what was said in it before
            records += center.records(thread, item, since if thread in his else min(since, now - FIRST))
        unsure = [t for t in center.doubt if t not in center.off]
        if center.doubt:    # the service failed in this run, so that nothing waits is not believed of any of these
            unsure += [t for t in waited if t in items and items[t]["status"] in OPEN and not center.off.get(t) and t not in unsure]
        if unsure:          # what waits on me can be among what was passed: the board is read again from there
            board = {key: was[key] for key in ("updated", "rest") if key in was}
        wrong = [text for text, so in ((UNSURE, unsure), (INCOMPLETE, "rest" in board)) if so]
        waits = [r["thread"] for r in records if r["kind"] == "ask"] + [t for t in waited if t in unsure]
        mine = [t for t, i in items.items() if center.mine_and_open(i)]
        return records, json.dumps({"at": now, "his": mine, "waits": waits, **board}), \
            {"unsure": unsure, **({"incomplete": ". ".join(wrong)} if wrong else {})}


def _position(text):
    """at: the time of the last run. his: threads of my open items in it. waits: threads of what waited on me,
    also when I finished that here. updated: up to where the board was read.
    rest: [offset, time of change, time to stop at or None] where looking for what I created stopped, when it is
    not finished."""
    try:
        was = json.loads(text)
        return was if isinstance(was, dict) else {}
    except ValueError:
        return {}


class _Center:
    def __init__(self, customer):
        self.url = setting(customer, "devcenter", "url").rstrip("/")
        self.me = my_id(customer, "devcenter")          # before the renewal: that costs a refresh token
        self.session = devcenter.renew(customer)
        self.off, self.doubt = {}, {}       # thread -> handOff or None; threads that were in an answer without them

    def is_me(self, person):
        return isinstance(person, str) and person.lower() == self.me.lower()

    def person(self, person):
        """An id as the rules compare it with me.devcenter."""
        return self.me if self.is_me(person) else person or ""

    def acts(self, item):
        return (self.off.get(self.thread(item)) or {}).get("viewerActs") is True

    def mine_and_open(self, item):
        return item["status"] in OPEN and any(self.is_me(item[who]) for who in ("assignedToPersonGuid", "testerPersonGuid", "createdBy"))

    def thread(self, item):
        thread = "%d/%s" % (item["itemNumber"], item["workItemId"])
        if not THREAD.fullmatch(thread):
            raise ValueError("not an item")
        return thread

    def page(self, arguments, offset):
        """(items, how many there are in all). Without a limit the service gives 50."""
        got = self.session.call("dev_center_list_work_items", {**arguments, "limit": PAGE, "offset": offset})
        self.hand_offs(got["items"])
        return got["items"], got["total"]

    def hand_offs(self, items):
        """Keeps why each item waits. When the service fails to work that out it does so for a whole answer, and
        says null as if nothing waits. A task, and what is held for a person, always has a reason: without one
        none of that answer counts."""
        live = [i for i in items if i["status"] in OPEN]
        failed = any("handOff" not in i or i["handOff"] is None and (
            i.get("kind") == "task" or i["status"] == "backlog" and i.get("triageState") == "ready-for-human") for i in live)
        for item in live:
            thread, off = self.thread(item), item.get("handOff")
            if off or not failed:
                self.off[thread] = off
            else:
                self.doubt[thread] = True
                if not self.off.get(thread):
                    self.off.pop(thread, None)

    def pages(self, arguments):
        found = []
        while True:
            items, total = self.page(arguments, len(found))
            found += items
            if len(found) >= total:
                return found
            if not items:
                raise SourceError("did not give all pages of a list")

    def mine(self, status):
        """The items with this status that I have as assignee or tester."""
        items = self.pages({"mine": True, "status": status})
        if not all(self.is_me(i["assignedToPersonGuid"]) or self.is_me(i["testerPersonGuid"]) for i in items):
            raise SourceError("does not know me.devcenter of customer.json as the one who signed in")
        return items

    def by_id(self, threads):
        """{thread: item}. One that was archived does not come back."""
        found, ids = {}, [THREAD.fullmatch(t).group(2) for t in threads]
        for start in range(0, len(ids), PAGE):
            for item in self.pages({"ids": ids[start:start + PAGE]}):
                if self.thread(item) not in threads:
                    raise SourceError("gave items that were not asked")
                found[self.thread(item)] = item
        return found

    def board(self, was):
        """(items that I created or that wait on me, the position), from all items, the last changed first:
        there is no question for what I created. The first run reads them all, as far as PAGES and SCAN go. The
        next ones read what has changed since, and go on where that one stopped."""
        self.left, self.until = PAGES, time.monotonic() + SCAN
        found, last, rest = [], was.get("updated"), was.get("rest")
        floor = None if last is None else last - OVERLAP
        newest, stopped = self.scan(0, floor, found)
        if stopped:                 # what an earlier run left over is behind this
            rest = [*stopped, rest[2] if rest else floor]
        elif rest:
            offset, oldest, floor = rest
            offset = max(offset - PAGE, 0)
            while offset and not self.reaches(offset, oldest):       # archived items moved the others up
                offset = max(offset - PAGE, 0)
            stopped = self.scan(offset, floor, found)[1]
            rest = [*stopped, floor] if stopped else None
        return found, {"updated": last if newest is None else newest, **({"rest": rest} if rest else {})}

    def reaches(self, offset, oldest):
        items = self.page({"sort": "updated"}, offset)[0]
        return bool(items) and items[0]["updatedAt"] >= oldest

    def scan(self, offset, stop, found):
        """Adds to found. Returns (the time of the newest change, where it had to stop or None)."""
        newest = None
        while True:
            items, total = self.page({"sort": "updated"}, offset)
            self.left -= 1
            offset += len(items)
            if not items:
                return newest, None
            newest = items[0]["updatedAt"] if newest is None else newest
            found += [i for i in items if self.is_me(i["createdBy"]) or self.acts(i)]
            oldest = items[-1]["updatedAt"]
            if offset >= total or stop is not None and oldest < stop:
                return newest, None
            if self.left <= 0 or time.monotonic() > self.until:
                return newest, [offset, oldest]

    def link(self, thread):
        return "%s/admin/dev-center/items/%s" % (self.url, thread.split("/")[0])

    def ticket(self, thread, ts, title, author, **data):
        key = "#" + thread.split("/")[0]
        return {"source": "devcenter", "key": key, "thread": thread, "kind": "ticket", "author": author or "",
                "mine": self.is_me(data["creator"]), "ts": ts, "link": self.link(thread), "text": title,
                "data": {"in_sprint": False, **data}}

    def archived(self, thread, now):
        return self.ticket(thread, now, "", "", status="archived", category="done", priority="", assignee="",
                           tester="", creator="", created=0)

    def records(self, thread, item, since):
        """The item, what waits on me in it, and the new comments when it is mine and open."""
        status, creator = item["status"], self.person(item["createdBy"])
        assignee, tester = self.person(item["assignedToPersonGuid"]), self.person(item["testerPersonGuid"])
        category = "done" if status == "done" else OPEN[status]
        records = [self.ticket(thread, item["updatedAt"], item["title"], item["creatorName"], status=status, category=category,
                               priority=str(item["priority"]), assignee=assignee, tester=tester, creator=creator,
                               created=item["createdAt"])]
        if status != "done":
            try:
                records += self.ask(thread, item)
                if self.me in (assignee, tester, creator):
                    records += self.comments(thread, item, since)
            except NotThere:            # archived since the list was read: the next run says so
                pass
        return records

    def ask(self, thread, item):
        """[what waits on me in this item], as Dev Center says it."""
        off = self.off.get(thread) or {}
        asked = off.get("state") == "decision"
        if off.get("state") == "manual" and self.is_me(item["assignedToPersonGuid"]):
            return []                   # that I have to do it is what the to-do says
        if not self.acts(item) and not (asked and self.is_me(item["createdBy"])):
            return []
        text, ts, rounds = off.get("why") or WHY.get(off.get("state"), "this waits on you"), item["updatedAt"], []
        if asked:
            got = self.session.call("dev_center_list_work_item_ask_rounds", {"workItemId": item["workItemId"], "state": "open"})
            rounds = sorted((r for r in got["rounds"] if r["state"] == "open"), key=lambda r: r["roundNumber"])
            questions = [ask for r in rounds for ask in r["asks"]]
            if not questions:
                return []               # answered since the list was read
            ts = max([stamp(r["openedAt"]) for r in rounds if r["openedAt"]] or [ts])
            more = len(questions) - 1
            text = " ".join(questions[0]["title"].split()) + (" (and %d more)" % more if more else "") + "\n" + \
                "\n\n".join("\n".join([*([ask["title"]] if more else []), ask["body"], *("- " + o["label"] for o in ask["options"])])
                            for ask in questions)
        return [{"source": "devcenter", "key": "#%d/ask" % item["itemNumber"], "thread": thread, "kind": "ask", "author": "",
                 "mine": False, "ts": ts, "link": self.link(thread), "text": self.readable(text.strip()),
                 "data": {"state": off.get("state"), "rounds": [r["roundId"] for r in rounds]}}]

    def comments(self, thread, item, since):
        """The comments that were written or edited since then. What the software factory and the system write
        counts only when it mentions me."""
        said = self.session.call("dev_center_list_comments", {"workItemId": item["workItemId"]})["comments"]
        records = []
        for c in said:
            called, person = any(self.is_me(m) for m in c["mentions"]), c["authorKind"] == "person"
            if max(c["createdAt"], c["editedAt"] or 0) < since or not (person or called):
                continue
            if not re.fullmatch(r"[0-9A-Za-z-]{1,64}", c["commentId"]):
                raise ValueError("not a comment id")
            text = self.readable(c["body"])
            if called and "@you" not in text:       # the text has only a name, and whose it is stands beside it
                text += "\n@you"
            records.append({"source": "devcenter", "key": "#%d/comment/%s" % (item["itemNumber"], c["commentId"]), "thread": thread,
                            "kind": "message", "author": c["authorName"] or "", "mine": person and self.is_me(c["createdBy"]),
                            "ts": c["createdAt"], "link": "%s#work-item-comment-%s" % (self.link(thread), c["commentId"]),
                            "text": text, "data": {}})
        return records

    def readable(self, text):
        """Without ids. No names: who is known changes from run to run, and so would an old message."""
        return MENTION.sub(lambda found: "@you" if self.is_me(found.group(1)) else "@someone", text)
