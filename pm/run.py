"""One run for one customer: collect, apply the rules, let the PM judge what is new, save.

    python3 -m pm.run <customer>

prints the result as JSON. It holds counts, names of sources and errors, never text of a message.
"""
import argparse
import fcntl
import json
import math
import os
import shutil
import signal
import sys
import time
import traceback
from pathlib import Path

from pm import config, judge, rules
from pm.http import SourceError
from pm.sources import azure, boards, devcenter, github, gitlab, jira, slack
from pm.store import Store

LIMIT = 30 * 60         # seconds; a run that takes longer is killed, and everything it saved stays
SOURCES = {"boards": boards.collect, "jira": jira.collect, "gitlab": gitlab.collect, "azure": azure.collect,
           "github": github.collect, "slack": slack.collect, "devcenter": devcenter.collect}
# launchd starts the office with a short PATH, and these are where `claude` gets installed
PROGRAMS = (str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin")


def run(customer_id: str, base: Path = config.BASE, now: float = None, sources: dict = None, ask=None) -> dict:
    """One run. It does not raise: `error` says why there was no complete run. A source or a judge that
    failed is not such an error; those are in `failed` and `judge_error`. `incomplete` names the sources that
    worked but could not read everything. `no_source` says that none of the configured sources worked, as when
    the computer woke up before its network did.
    sources: name -> collect function, instead of the real ones. ask: see judge.judge."""
    now = time.time() if now is None else now
    result = {"error": "", "failed": [], "incomplete": [], "no_source": False, "new": 0, "judged": 0, "left": 0, "cost_usd": 0.0,
              "judge_error": "", "waiting": 0, "waiting_old": 0, "news": 0}
    try:
        customer = config.load(customer_id, base)
    except config.ConfigError as e:
        return {**result, "error": str(e)}
    lock = None
    try:
        lock = config.lock(customer)
        store = Store(customer)
        try:
            try:
                _run(customer, store, now, SOURCES if sources is None else sources, ask or _ask, result)
            except Exception as e:
                result["error"] = _failure(e)
            store.add_run(now, **result)
        finally:
            store.close()
    except BlockingIOError:
        result["error"] = "already running"
    except Exception as e:
        result["error"] = _failure(e)
    finally:
        if lock is not None:
            os.close(lock)
    return result


def going_on(customer: dict) -> bool:
    """Whether a run for this customer is going on, whoever started it. Does not wait and creates nothing."""
    try:
        lock = os.open(str(customer["dir"] / "run.lock"), os.O_RDONLY)
    except OSError:
        return False                # no run yet
    try:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)        # shared: two that look do not see each other as a run
        fcntl.flock(lock, fcntl.LOCK_UN)        # closing is not enough while a process is being started: that has a copy
        return False
    except BlockingIOError:
        return True
    except OSError:
        return False                # a disk without locks: the run itself says what is wrong
    finally:
        os.close(lock)


def _failure(e):
    """What crashed, and where. Not the text of the exception: it could quote a message."""
    last = traceback.extract_tb(e.__traceback__)[-1]
    return "the run failed (%s in %s, line %s)" % (type(e).__name__, os.path.basename(last.filename), last.lineno)


def _ask(customer, payload, budget):
    if not shutil.which("claude"):
        raise judge.JudgeError("the claude command was not found: install Claude Code, or add its folder to the PATH", 0.0)
    return judge.ask_claude(customer, payload, budget)


def _run(customer, store, now, sources, ask, result):
    names = _names(customer, sources)
    collected = _collect(customer, store, now, sources, names, result)
    for name in list(collected):
        try:
            with store.transaction():       # whole or not at all: the rules look at what changed since the last run
                new = _save(customer, store, now, name, *collected[name])
            result["new"] += new
            if collected[name][2].get("incomplete"):
                result["incomplete"].append(name)
        except Exception as e:              # its position stays, so what it returned comes back in the next run
            del collected[name]
            _failed(store, now, name, "%s could not be saved (%s)" % (config.NAMES.get(name, name), type(e).__name__), result)
    # the boards are on this computer, so they say nothing about the others
    configured = [n for n in names if n != "boards"] or names
    result["no_source"] = all(n in result["failed"] for n in configured)
    rules.own_replies(store, now, read=collected)
    # without the tickets of today a board that is right could look wrong
    if "boards" in collected and "jira" in collected:
        _board_items(store, now, *collected["boards"][::2])
    judged = judge.judge(customer, store, now, ask)
    result.update(judged=judged["judged"], left=judged["left"], cost_usd=judged["cost_usd"], judge_error=judged["error"])
    rules.expire_news(store, now)
    store.purge(now)
    listed = [i for i in store.items(now) if i["state"] != "closed"]
    waiting = [rules.is_old(i, now) for i in listed if i["part"] == "waiting_on_you"]
    result.update(waiting=waiting.count(False), waiting_old=waiting.count(True),
                  news=sum(i["part"] == "news" for i in listed))


def _names(customer, sources):
    """The sources of this customer. The boards need no settings of their own, only his folders. They come
    first: they say which tickets to look up."""
    return [n for n in sources if n == "boards"] + [n for n in customer["sources"] if n != "boards"]


def _failed(store, now, name, wrong, result, position=None):
    store.source_failed(name, wrong, now, position)
    result["failed"].append(name)


def _save(customer, store, now, name, records, position, meta):
    """Everything one source returned, and only then its position. Returns how many records are new. A source
    that could not read everything says so in meta "incomplete": it worked, but the page must not call it ok.
    "unsure" in meta: threads of which it is not known whether they still wait on the user.
    Board rows are not saved, see _board_items."""
    kinds = {kind: [r for r in records if r["kind"] == kind] for kind in ("message", "reply", "ticket", "mr", "ask")}
    new = sum(store.record(r["source"], r["key"]) is None for found in kinds.values() for r in found)
    rules.gone(store, [r for r in records if r["kind"] == "gone"])
    for r in kinds["message"] + kinds["reply"]:
        store.put(r)
    me, earlier = customer["me"].get(name), store.sources().get(name, {})
    rules.tickets(store, kinds["ticket"], earlier.get("ok_at") is not None, now, str(me) if me else None)
    rules.merge_requests(store, kinds["mr"], now)
    rules.asks(store, name, kinds["ask"], {r["thread"] for r in kinds["ticket"]} - set(meta.get("unsure", ())))
    for key, value in meta.items():
        if key not in ("incomplete", "unsure"):
            store.set_meta(key, value)
    store.source_ok(name, position, now)
    if meta.get("incomplete"):
        store.source_failed(name, meta["incomplete"], now)
        store.set_meta("incomplete_" + name, meta["incomplete"])        # tells it from the error of a source that failed
    return new


def _collect(customer, store, now, sources, names, result):
    """{name: (records, position, meta)} of the sources that worked."""
    before, collected = store.sources(), {}
    for name in names:
        learned = None
        known = [i["thread"] for i in store.items(math.inf) if i["source"] == name]
        if name == "jira" and "boards" in collected:
            known += _board_tickets(store, collected["boards"][0])
        try:
            if name not in sources:
                raise SourceError("%s is not a source this version knows" % name)
            position = before.get(name, {}).get("position", "")
            collected[name] = sources[name](customer, position, now, tuple(dict.fromkeys(known)))
            continue
        except SourceError as e:
            wrong, learned = str(e), e.position
        except Exception as e:              # only its type: the text could quote a message
            wrong = "%s failed (%s)" % (config.NAMES.get(name, name), type(e).__name__)
        _failed(store, now, name, wrong, result, learned)
    return collected


def _differences(store, records):
    """(the tickets in the store by key, where these board rows and the tickets differ)"""
    tickets = {r["key"]: r for r in store.records(source="jira") if r["kind"] == "ticket"}
    return tickets, rules.board_differences(list(tickets.values()), [{"key": r["key"], **r["data"]} for r in records])


def _board_tickets(store, records):
    """The tickets to look up for the boards: those of rows that are not finished, and those that differ
    from the ticket as it was last read, because it can have changed since."""
    return [r["key"] for r in records if not rules.finished(r["data"]["status"], r["key"])] + \
           [d["key"] for d in _differences(store, records)[1]]


def _board_items(store, now, records, meta):
    """One news item per difference. It is offered only when the difference is new or has changed, so
    one that expired stays away. A difference that is gone closes its item; its record then changes,
    so that the same difference is new when it comes back."""
    tickets, differences = _differences(store, records)
    unread, still = {p["path"] for p in meta.get("board_problems", ())}, set()
    for d in differences:
        thread = "%s#%s" % (d["path"], d["key"])
        still.add(thread)
        text = "%s: %s in Jira, %s on the board" % (d["key"], d["jira"], d["board"] or "no status")
        record = {"source": "boards", "key": thread, "thread": thread, "kind": "board", "author": "", "mine": False,
                  "ts": now, "link": tickets[d["key"]]["link"], "text": text, "data": {"path": d["path"], "differs": True}}
        with store.transaction():
            if store.put(record) != "same":
                store.add_item("news", rules.clip(record["text"]), thread, [record], by="rule")
    for r in store.records(source="boards"):
        if r["data"]["differs"] and r["thread"] not in still and r["data"]["path"] not in unread:
            with store.transaction():
                store.put({**r, "text": "", "data": {**r["data"], "differs": False}})
                for i in store.items(math.inf):
                    if i["thread"] == r["thread"]:
                        store.update_item(i["id"], "rule", state="closed")


def _stop(*_):
    """The time is over: end this process, and the calls to Claude when the process group is ours."""
    if os.getpgrp() == os.getpid():
        os.killpg(os.getpid(), signal.SIGKILL)
    os.kill(os.getpid(), signal.SIGKILL)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m pm.run", description=__doc__.split("\n")[0])
    ap.add_argument("customer")
    ap.add_argument("--base", type=Path, default=config.BASE, help="the folder with the customers")
    args = ap.parse_args(argv)
    # The office kills a run after LIMIT. This is for when the office itself stopped meanwhile.
    signal.signal(signal.SIGALRM, _stop)
    signal.alarm(LIMIT + 60)
    os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", os.defpath), *PROGRAMS])
    result = run(args.customer, args.base)
    print(json.dumps(result))
    return 1 if result["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
