"""The decisions made by code: no AI and no network.

The run hands over what the sources collected. These functions compare it with the store and change
the list. They close items only because of what the user or the tracker did, never because of what
someone else wrote.
"""
import math
import re

DAY = 86400
OLD_AFTER = 14 * DAY
FINISHED = ("done", "closed", "rejected", "merged")


def clip(text):
    """One line of at most 120 characters."""
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "..."


def since(item, now) -> float:
    """What the age of an item counts from: its newest message, the end of its snooze, or when it was
    reopened, whichever is last. When the item has none of these, when it was made."""
    until = item.get("until")
    times = [item.get("ts"), item.get("reopened_at"), until if until is not None and until <= now else None]
    times = [t for t in times if t is not None]
    return max(times) if times else item["opened_at"]


def is_old(item, now) -> bool:
    """The one rule for "older than two weeks": the page and the morning push count by it."""
    return now - since(item, now) > OLD_AFTER


def _live(store):
    """Open items, and all snoozed ones, also those that are not due yet."""
    return store.items(math.inf)


def _close(store, items):
    return [i["id"] for i in items if store.update_item(i["id"], "rule", state="closed")]


def _rule_items(store, thread):
    """The live items the rules made on this thread."""
    return [i for i in _live(store) if i["thread"] == thread and i["made_by"] == "rule"]


def _discussions(store, item):
    """{discussion: its notes that the item is about, oldest first}"""
    about = {}
    for r in store.item_records(item["id"]):
        if r["data"].get("discussion"):
            about.setdefault(r["data"]["discussion"], []).append(r)
    return about


def _resolved(store, item, discussions):
    """Those of these discussions that the stored merge request no longer has among its open ones. Nothing
    for an item that the user brought back: the tracker does not say whether that was before or after."""
    request = store.record(item["source"], item["thread"])
    still_open = request["data"].get("open_discussions") if request else None
    if still_open is None or item["reopened_at"]:
        return set()
    return set(discussions) - set(still_open)


def _answered(store, item, read):
    if item["part"] not in ("waiting_on_you", "waiting_on_them") or item["ts"] is None:
        return False
    about = _discussions(store, item)
    resolved = _resolved(store, item, about) if read is None or item["source"] in read else set()
    if item["part"] == "waiting_on_them":
        return bool(about) and resolved == set(about)
    if any(r["kind"] == "ask" for r in store.item_records(item["id"])):
        return False            # a comment is no answer to it: the tracker says when it is answered, see asks
    records = store.records(thread=item["thread"], source=item["source"])
    # a question in a chat can be answered in a thread under it: that thread has the key of the question
    under = {r["key"] for r in store.item_records(item["id"])} - {item["thread"]}
    records += [r for key in under for r in store.records(thread=key, source=item["source"])]
    # what the PM read up to and in the check that listed the item is no answer to it: a long chat takes more
    # than one call, and a question that stays too long is better than one that leaves unanswered
    known = store.read_before(item["id"])
    replies = [r for r in records if r["kind"] in ("message", "reply") and r["mine"] and (r["source"], r["key"]) not in known]
    reopened = item["reopened_at"] or 0
    if about:       # each discussion where someone else wrote what the item is about needs its own answer
        asked = [d for d, notes in about.items() if not all(n["mine"] for n in notes)] or about
        return all(d in resolved or any(r["data"].get("discussion") == d and r["ts"] > max(about[d][-1]["ts"], reopened)
                                        for r in replies) for d in asked)
    # open discussions on my merge request, or a vote against it: the tracker says when those are answered,
    # see merge_requests. GitHub also says when a review is: as long as it asks mine, it is not
    if any(r["kind"] == "mr" and r["data"]["state"] not in FINISHED
           and (r["data"]["mine"] and (r["data"]["open_notes_for_me"] or r["data"].get("vote_against"))
                or r["data"].get("answered_by_tracker") and r["data"]["reviewer_me"]) for r in records):
        return False
    # a review is answered by a comment after the request, also when the author wrote something after that
    # without a note of the request I was a reviewer from the start; the record's own time moves on
    requests = [r["data"].get("review_asked_at") or r["data"].get("created")
                for r in store.item_records(item["id"]) if r["kind"] == "mr"]
    return any(r["ts"] > max(max(filter(None, requests), default=item["ts"]), reopened) for r in replies)


def own_replies(store, now, read=None) -> list:
    """Take out of "waiting_on_you" what the user has answered since, and out of both waiting parts what was
    resolved. Returns the ids. read: the sources whose answer this run saved, None for all; discussions of
    another source do not count as resolved."""
    return _close(store, [i for i in _live(store) if _answered(store, i, read)])


def _merge_outcome(data):
    """(part, group, what to say) of a merge request, or None when it asks nothing of the user."""
    if data["state"] in FINISHED:
        return None
    if not data["mine"]:
        return ("waiting_on_you", "", "review asked") if data["reviewer_me"] else None
    if data["open_notes_for_me"]:
        return "waiting_on_you", "", "answer the open comments"
    if data.get("vote_against"):        # Azure DevOps: -5 waiting for the author, -10 rejected
        return "waiting_on_you", "", "a reviewer rejected it" if data["vote_against"] <= -10 else "a reviewer waits for your changes"
    if data.get("approved"):
        return "to_do", "in_progress", data.get("approved_says", "approved, not completed yet")
    if data["has_reviewer"]:
        return "waiting_on_them", "", "waiting for the review"
    return "to_do", "in_progress", "no reviewer yet"


def _asked_again(old, new):
    """Whether my review was asked after the last time we saw."""
    return not new["mine"] and (new.get("review_asked_at") or 0) > (old.get("review_asked_at") or 0)


def merge_requests(store, records, now) -> None:
    """An item is offered only when the outcome changes or my review is asked again: a rule that closed
    one does not hold back a new one, so offering it every run would bring it back every run."""
    for r in records:
        with store.transaction():
            _merge_request(store, r, now)


def _asked_anew(old, new, now):
    """Azure DevOps: since when my review is asked, so that what I wrote before does not answer it. Its threads
    tell most events, "asked_event" is the newest; when it is asked again and they tell nothing newer, it
    happened between the last run and this one. The time stays, so that the item comes back once."""
    if "asked_event" not in new:
        return
    if new["state"] in FINISHED:
        new["asked_event"] = old.get("asked_event")     # its threads are not read
    elif new["reviewer_me"]:
        event = new["asked_event"]
        if old["reviewer_me"] and old["state"] not in FINISHED:
            new["review_asked_at"] = max(filter(None, (event, old.get("review_asked_at"))), default=None)
        elif not (event or 0) > (old.get("asked_event") or 0):
            new["review_asked_at"] = now


def _merge_request(store, r, now):
    old = store.record(r["source"], r["key"])
    if old:
        _asked_anew(old["data"], r["data"], now)
    store.put(r)
    before = _merge_outcome(old["data"]) if old else None
    after = _merge_outcome(r["data"])
    if r["data"]["state"] in FINISHED:
        if not old or old["data"]["state"] not in FINISHED:
            _close(store, [i for i in _live(store) if i["thread"] == r["thread"]])
    elif before != after or after and _asked_again(old["data"], r["data"]):
        if before != after:
            _close(store, _rule_items(store, r["thread"]))
        if after:
            part, group, say = after
            item = store.add_item(part, clip("%s: %s. %s" % (r["key"], say, r["text"])), r["thread"], [r],
                                  by="rule", group=group)
            store.update_item(item, "rule", state="open")       # asked again while it was snoozed


def gone(store, records) -> None:
    """What the tracker does not have any more under this key, such as a deleted or moved issue: finished, as
    a merge request and as a ticket, and its items close. Its messages that wait for the PM count as judged:
    one would put it on the list again, and nothing reads it any more to close that."""
    for r in records:
        with store.transaction():
            old = store.record(r["source"], r["key"])
            # only when it gets finished, as merge requests and tickets: what is brought back later stays
            if old and old["data"].get("state") not in FINISHED and old["data"].get("category") != "done":
                store.put({**old, "data": {**old["data"], "state": "closed", "category": "done"}})
                _close(store, [i for i in _live(store) if i["thread"] == r["thread"]])
                store.mark_judged([m for m in store.unjudged()
                                   if (m["source"], m["thread"]) == (r["source"], r["thread"])])


def asks(store, source, records, read) -> None:
    """What the tracker itself says waits on the user: an item when it is new, asked again or changed. It
    leaves when a ticket was read (its thread is in `read`) without it; the record then changes, so that the
    same question is new when it comes back."""
    for r in records:
        with store.transaction():
            if store.put(r) != "same":
                key = r["key"].split("/")[0]
                about = "%s: %s (%s)" % (key, r["text"].split("\n")[0], store.record(source, key)["text"])
                item = store.add_item("waiting_on_you", clip(about), r["thread"], [r], by="rule")
                store.update_item(item, "rule", state="open")       # asked again while it was snoozed
    still = {r["key"] for r in records}
    for r in store.records(source=source):
        if r["kind"] == "ask" and r["data"] and r["thread"] in read and r["key"] not in still:
            with store.transaction():
                store.put({**r, "text": "", "data": {}})
                _close(store, [i for i in _rule_items(store, r["thread"]) if i["part"] == "waiting_on_you"])


def _with_me(data, me):
    """Whether I have this ticket: as its assignee, or as its tester in a tracker that has those."""
    return me in (data["assignee"], data.get("tester", ""))


def to_do_group(ticket: dict, me: str) -> str:
    data = ticket["data"]
    if not _with_me(data, me):
        return "created"
    if data["category"] == "indeterminate":
        return "in_progress"
    return "sprint" if data["in_sprint"] else "assigned"


def _changes(old, new):
    said = []
    for field, name in (("status", "status"), ("priority", "priority"), ("in_sprint", "sprint")):
        was, now = old[field], new[field]
        if was != now:
            if field == "in_sprint":
                was, now = ("yes" if was else "no"), ("yes" if now else "no")
            said.append("%s %s -> %s" % (name, was or "none", now or "none"))
    return ", ".join(said)


def tickets(store, records, seen_before, now, me) -> None:
    """seen_before: an earlier run has read the tickets, so an unknown one is new."""
    for r in records:
        with store.transaction():
            _ticket(store, r, seen_before, now, me)


def _ticket(store, r, seen_before, now, me):
    old = store.record(r["source"], r["key"])
    store.put(r)
    data = r["data"]
    if data["category"] == "done":
        # only when it gets finished: what is asked about it later stays
        if not old or old["data"]["category"] != "done":
            _close(store, [i for i in _live(store) if i["thread"] == r["thread"]])
        return
    # to_do before news: see Store.add_item
    if _with_me(data, me) or data["creator"] == me:
        store.add_item("to_do", clip("%s: %s" % (r["key"], r["text"])), r["thread"], [r], by="rule",
                       group=to_do_group(r, me))
    elif old and (_with_me(old["data"], me) or old["data"]["creator"] == me):
        _close(store, [i for i in _rule_items(store, r["thread"]) if i["part"] == "to_do"])
    news = _news(store, r, old, seen_before, now, me)
    if news:
        store.add_item("news", clip(news), r["thread"], [r], by="rule")


def _news(store, r, old, seen_before, now, me):
    """What to say under "news", or an empty string."""
    data, key, title = r["data"], r["key"], r["text"]
    if not old:
        if not seen_before:
            return ""
        if data["created"] >= now - 14 * DAY:
            return "%s is new: %s" % (key, title)
        return "%s is now assigned to you: %s" % (key, title) if _with_me(data, me) else ""
    changes = _changes(old["data"], data)
    if not changes:
        return ""
    unread = [i["summary"] for i in _rule_items(store, r["thread"]) if i["part"] == "news"]
    if not unread:
        return "%s: %s. %s" % (key, changes, title)
    # the newest first: what does not fit is cut off at the end
    return "%s: %s; %s" % (key, changes, unread[0][len(key):].lstrip(": "))


def finished(status, key):
    """Whether a status as written on a board means finished: its first word counts, after "Jira" and
    after a list of tickets with this one in it. Behind other tickets it is not about this one."""
    text = status.lower()
    tickets = re.match(r"[^a-z]*(?:[a-z][a-z0-9_]*-\d+(?:\W+and\b)?[^a-z]*)+", text)
    if tickets and key.lower() in re.findall(r"[a-z][a-z0-9_]*-\d+", tickets.group()):
        text = text[tickets.end():]
    return re.match(r"[^a-z]*(?:jira\b[^a-z]*)?([a-z]*)", text).group(1) in FINISHED


def board_differences(tickets: list, rows: list) -> list:
    """Tickets that are finished on one side only: the board, or the tracker. A board can list a
    ticket more than once, for example in its history: it differs only when all those rows do."""
    known = {t["key"]: t["data"] for t in tickets}
    listed = {}
    for row in rows:
        listed.setdefault((row["path"], row["key"]), []).append(row["status"])
    found = []
    for (path, key), statuses in listed.items():
        data = known.get(key)
        if data is None:
            continue
        done = data["category"] == "done"
        if all(finished(s, key) != done for s in statuses):
            found.append({"key": key, "jira": data["status"], "board": statuses[0], "path": path})
    return found


def expire_news(store, now) -> None:
    """News is closed 7 days after the last activity on it, after it was last opened, and after the date
    it was snoozed to."""
    _close(store, [i for i in _live(store) if i["part"] == "news"
                   and max(i["ts"] or 0, i["opened_at"], i["until"] or 0) < now - 7 * DAY])
