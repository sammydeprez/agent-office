"""The decisions made by code: no AI and no network.

The run hands over what the sources collected. These functions compare it with the store and change
the list. They close items only because of what the user or the tracker did, never because of what
someone else wrote.
"""
import math
import re

DAY = 86400
FINISHED = ("done", "closed", "rejected", "merged")


def clip(text):
    """One line of at most 120 characters."""
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "..."


def _live(store):
    """Open items, and all snoozed ones, also those that are not due yet."""
    return store.items(math.inf)


def _close(store, items):
    return [i["id"] for i in items if store.update_item(i["id"], "rule", state="closed")]


def own_replies(store, now) -> list:
    """Take out of "waiting_on_you" what the user has answered since. Returns the ids."""
    answered = [
        item for item in _live(store)
        if item["part"] == "waiting_on_you" and item["ts"] is not None
        and any(r["kind"] == "message" and r["mine"] and r["ts"] > item["ts"]
                for r in store.records(thread=item["thread"], source=item["source"]))]
    return _close(store, answered)


def _merge_outcome(data):
    """(part, group, what to say) of a merge request, or None when it asks nothing of the user."""
    if data["state"] in FINISHED:
        return None
    if not data["mine"]:
        return ("waiting_on_you", "", "review asked") if data["reviewer_me"] else None
    if data["open_notes_for_me"]:
        return "waiting_on_you", "", "answer the open comments"
    if data["has_reviewer"]:
        return "waiting_on_them", "", "waiting for the review"
    return "to_do", "in_progress", "no reviewer yet"


def merge_requests(store, records, now) -> None:
    """An item is offered only when the outcome changes: a rule that closed one does not hold back a
    new one, so offering it every run would bring it back every run."""
    for r in records:
        old = store.record(r["source"], r["key"])
        store.put(r)
        before = _merge_outcome(old["data"]) if old else None
        after = _merge_outcome(r["data"])
        items = [i for i in _live(store) if i["thread"] == r["thread"]]
        if r["data"]["state"] in FINISHED:
            if not old or old["data"]["state"] not in FINISHED:
                _close(store, items)
        elif before != after:
            if before:          # only the item made here: it links to the merge request itself
                _close(store, [i for i in items if i["part"] == before[0] and i["link"] == old["link"]])
            if after:
                part, group, say = after
                store.add_item(part, clip("%s: %s. %s" % (r["key"], say, r["text"])), r["thread"], [r],
                               by="rule", group=group)


def to_do_group(ticket: dict, me: str) -> str:
    data = ticket["data"]
    if data["assignee"] != me:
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
        old = store.record(r["source"], r["key"])
        store.put(r)
        data, key = r["data"], r["key"]
        items = [i for i in _live(store) if i["thread"] == r["thread"]]
        if data["category"] == "done":
            # only when it gets finished: what is asked about it later stays
            if not old or old["data"]["category"] != "done":
                _close(store, items)
            continue
        # to_do before news: see Store.add_item
        if me in (data["assignee"], data["creator"]):
            store.add_item("to_do", clip("%s: %s" % (key, r["text"])), r["thread"], [r], by="rule",
                           group=to_do_group(r, me))
        elif old and me in (old["data"]["assignee"], old["data"]["creator"]):
            _close(store, [i for i in items if i["part"] == "to_do" and i["link"] == old["link"]])
        news = ""
        if old:
            changes = _changes(old["data"], data)
            if changes:
                news = "%s: %s. %s" % (key, changes, r["text"])
        elif seen_before:
            news = "%s is new: %s" % (key, r["text"])
        if news:
            store.add_item("news", clip(news), r["thread"], [r], by="rule")


def board_differences(tickets: list, rows: list) -> list:
    """Tickets that are finished on one side only: the board, or the tracker."""
    known = {t["key"]: t["data"] for t in tickets}
    found = []
    for row in rows:
        data = known.get(row["key"])
        if data is None:
            continue
        word = re.match(r"\W*([a-z]*)", row["status"].lower()).group(1)
        if (word in FINISHED) != (data["category"] == "done"):
            found.append({"key": row["key"], "jira": data["status"], "board": row["status"], "path": row["path"]})
    return found


def expire_news(store, now) -> None:
    """News is closed 7 days after the last activity on it."""
    _close(store, [i for i in _live(store)
                   if i["part"] == "news" and i["ts"] is not None and i["ts"] < now - 7 * DAY])
