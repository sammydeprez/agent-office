"""Run with: python3 -m unittest tests.test_pm

Nothing here touches real data: every test works in a temporary folder with made-up customers,
and the Keychain command is a fake.
"""
import base64
import contextlib
import fcntl
import hashlib
import itertools
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import tracemalloc
import unittest
import urllib.parse
from http import client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
from pm import config, http, judge, rules, run, signin, store  # noqa: E402
from pm import devcenter as devcenter_client  # noqa: E402
from pm.sources import azure, boards, devcenter, github, gitlab, jira, slack  # noqa: E402

DAY = 86400


def rec(key="m1", thread="t1", ts=100.0, **more):
    return {"source": "slack", "key": key, "thread": thread, "kind": "message", "author": "Anna", "mine": False,
            "ts": ts, "link": "https://chat.example/" + key, "text": "can you check " + key, "data": {}, **more}


class CustomerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def customer(self, cid="acme", **more):
        folder = self.base / cid
        folder.mkdir(exist_ok=True)
        (folder / "customer.json").write_text(json.dumps({"name": cid.title(), "folders": ["/w/" + cid], **more}))
        return folder

    def open(self, cid="acme"):
        self.customer(cid)
        s = store.Store(config.load(cid, self.base))
        self.addCleanup(s.close)
        return s


def fake_command(test, name, script):
    """A command of this name, first on the PATH."""
    cmd = test.base / name
    cmd.write_text("#!/bin/sh\n" + script + "\n")
    cmd.chmod(0o700)
    patch = mock.patch.dict(os.environ, {"PATH": str(test.base) + os.pathsep + "/usr/bin:/bin"})
    patch.start()
    test.addCleanup(patch.stop)


class ConfigTest(CustomerTest):
    def test_load_fills_in_the_defaults(self):
        folder = self.customer()
        got = config.load("acme", self.base)
        self.assertEqual(got, {"id": "acme", "dir": folder, "name": "Acme", "folders": ["/w/acme"], "real_folders": ["/w/acme"], "level": "read",
                               "me": {}, "sources": {}, "run_at": "07:30", "model": "sonnet", "budget_usd": 0.5})

    def test_customer_id_cannot_leave_the_folder(self):
        self.customer("globex")
        (self.base / "a" / "b").mkdir(parents=True)
        (self.base / "a" / "b" / "customer.json").write_text('{"name": "B", "folders": []}')
        inside = self.base / "acme"
        inside.mkdir()
        for bad in ("../globex", "a/b", "", "acme\n", "x" * 31):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.load(bad, inside if bad.startswith("..") else self.base)

    def test_unknown_level_is_refused(self):
        self.customer(level="act")
        with self.assertRaises(config.ConfigError):
            config.load("acme", self.base)

    def test_wrong_values_are_refused(self):
        for bad in ({"name": ""}, {"folders": ["w/acme"]}, {"folders": "/w"}, {"me": []}, {"sources": []},
                    {"run_at": "25:00"}, {"model": ""}, {"budget_usd": "1"}, {"budget_usd": 0},
                    {"budget_usd": float("inf")}):
            self.customer(**bad)
            with self.assertRaises(config.ConfigError, msg=str(bad)):
                config.load("acme", self.base)

    def test_customers_lists_only_valid_ones_by_name(self):
        self.customer("globex", name="Alpha")
        self.customer("acme", name="Beta")
        self.customer("broken", level="act")
        self.assertEqual([c["id"] for c in config.customers(self.base)], ["globex", "acme"])
        self.assertEqual(config.customers(self.base / "missing"), [])

    def test_unreadable_customer_is_shown_as_broken(self):
        self.customer("acme")
        (self.base / "dead-link").mkdir()
        (self.base / "dead-link" / "customer.json").symlink_to(self.base / "missing.json")
        locked = self.customer("locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        (self.base / "no-settings").mkdir()
        (self.base / ".DS_Store").write_text("")
        self.customer("odd", folders=["/w/\0"])
        found, broken = config.load_all(self.base)
        self.assertEqual([c["id"] for c in found], ["acme", "odd"])
        self.assertEqual([b["id"] for b in broken], ["dead-link", "locked"])


class SecretTest(CustomerTest):
    def security(self, script):
        fake_command(self, "security", script)

    def test_secret_asks_for_this_customer_and_name(self):
        self.security('echo "$*"')
        self.assertEqual(config.secret("acme", "jira"), "find-generic-password -s agent-office-acme-jira -w")

    def test_secret_error_does_not_contain_the_secret(self):
        self.security("echo hunter2; echo hunter2 >&2; exit 1")
        with self.assertRaises(config.ConfigError) as e:
            config.secret("acme", "jira")
        shown = "".join(traceback.format_exception(type(e.exception), e.exception, e.exception.__traceback__))
        self.assertNotIn("hunter2", shown)
        self.assertIn("agent-office-acme-jira", str(e.exception))

    def test_a_saved_secret_is_never_an_argument(self):
        tool = self.base / "keychain.py"
        tool.write_text("""import json, pathlib, shlex, sys
here = pathlib.Path(__file__).parent
with (here / "arguments").open("a") as f: f.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:] == ["-i"]:
    words = shlex.split(sys.stdin.readline())
    (here / "words").write_text(json.dumps(words))
    if not (here / "full").exists(): (here / "kept").write_text(words[-1])
    sys.exit("hunter2" if (here / "full").exists() else 0)
print((here / "kept").read_text())
""")
        self.security('exec "%s" "%s" "$@"' % (sys.executable, tool))
        value = json.dumps({"client_id": 'a"b\\c $HOME `x`', "refresh_token": "hunter2"})
        config.save_secret("acme", "devcenter", value)
        words = json.loads((self.base / "words").read_text())
        self.assertEqual((words[0], words[1], words[2], words[4:]), ("add-generic-password", "-U", "-a", ["-s", "agent-office-acme-devcenter", "-w", value]))
        self.assertEqual((self.base / "arguments").read_text().split("\n")[0], "-i")
        self.assertNotIn("hunter2", (self.base / "arguments").read_text())
        (self.base / "full").write_text("")
        for bad in (value + " ", "two\nlines", "x" * 5000):         # refused by the Keychain, or not even tried
            with self.assertRaises(config.ConfigError) as e:
                config.save_secret("acme", "devcenter", bad)
            shown = "".join(traceback.format_exception(type(e.exception), e.exception, e.exception.__traceback__))
            self.assertNotIn("hunter2", shown)
            self.assertEqual(str(e.exception), "cannot save agent-office-acme-devcenter in the Keychain")
        (self.base / "arguments").unlink()          # a line break would start a second command
        with mock.patch.object(config.getpass, "getuser", lambda: "kim\ndelete-generic-password"), self.assertRaises(config.ConfigError):
            config.save_secret("acme", "devcenter", value)
        self.assertFalse((self.base / "arguments").exists())

    def test_empty_secret_is_an_error(self):
        self.security("echo")
        with self.assertRaisesRegex(config.ConfigError, "empty"):
            config.secret("acme", "jira")

    def test_has_secret_asks_without_reading_it(self):
        asked = self.base / "asked"
        # what it prints and how it ends: found, not found, locked
        for code, answer in ((0, True), (44, False), (36, None), (1, None)):
            self.security('echo "$*" > %s; echo hunter2; exit %d' % (asked, code))
            self.assertIs(config.has_secret("acme", "jira"), answer, code)
            self.assertEqual(asked.read_text().split(), ["find-generic-password", "-s", "agent-office-acme-jira"])
        for broken in (subprocess.TimeoutExpired("security", 10), FileNotFoundError("security")):
            with mock.patch.object(config.subprocess, "run", side_effect=broken):
                self.assertIsNone(config.has_secret("acme", "jira"))


class StoreTest(CustomerTest):
    def setUp(self):
        super().setUp()
        self.s = self.open()

    def add(self, *records, part="waiting_on_you", summary="Anna asks", **more):
        for r in records:
            self.s.put(r)
        return self.s.add_item(part, summary, records[0]["thread"], list(records), **more)

    def row(self, item_id):
        return dict(self.s.db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone())

    def test_two_customers_have_two_files(self):
        other = self.open("globex")
        self.s.put(rec())
        self.assertIsNone(other.record("slack", "m1"))
        self.assertEqual(other.records(), [])
        self.assertNotEqual(self.s.path, other.path)

    def test_files_are_private(self):
        folder = self.customer("globex")
        folder.chmod(0o755)
        (folder / "pm.db").touch(0o644)
        s = self.open("globex")
        s.put(rec())
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        for name in ("pm.db", "pm.db-wal", "pm.db-shm", "customer.json"):
            self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600, name)

    def test_put_reports_new_same_changed(self):
        r = rec(data={"a": 1})
        self.assertEqual(self.s.put(r), "new")
        self.assertEqual(self.s.put(r), "same")
        self.assertEqual(self.s.record("slack", "m1"), r)
        self.s.mark_judged([r])
        self.assertEqual(self.s.unjudged(), [])
        edited = dict(r, text="can you check it today")
        self.assertEqual(self.s.put(edited), "changed")
        self.assertEqual(self.s.unjudged(), [edited])
        self.assertEqual(self.s.put(dict(edited, data={"a": 2})), "changed")

    def test_half_an_emoji_is_saved(self):
        s, half = self.open(), "cut \ud83d"
        r = rec(text=half, author=half, link=half, data={half: [half, {"n": 1}]})
        self.assertEqual(s.put(r), "new")
        saved, = s.unjudged()
        self.assertEqual((saved["text"], saved["author"], saved["link"], saved["data"]),
                         ("cut ?", "cut ?", "cut ?", {"cut ?": ["cut ?", {"n": 1}]}))
        self.assertEqual(r, saved)                  # the rules go on with what was saved
        self.assertEqual(s.put(rec(text=half, author=half, link=half, data={half: [half, {"n": 1}]})), "same")
        s.mark_judged([saved])
        self.assertEqual(s.unjudged(), [])
        rules.tickets(s, [ticket(title=half)], False, 1000.0, "me-1")
        self.assertEqual([i["summary"] for i in s.items(1000.0)], ["SHOP-142: cut ?"])

    def test_edit_during_the_judging_stays_unjudged(self):
        self.s.put(rec())
        batch = self.s.unjudged()
        self.s.put(rec(text="edited meanwhile"))
        self.s.mark_judged(batch)
        self.assertEqual(len(self.s.unjudged()), 1)

    def test_only_messages_are_unjudged_and_records_are_oldest_first(self):
        for r in (rec("m2", ts=200.0), rec("m1", ts=100.0), rec("A-1", "A-1", 50.0, source="jira", kind="ticket")):
            self.s.put(r)
        self.assertEqual([r["key"] for r in self.s.unjudged()], ["m1", "m2"])
        self.assertEqual([r["key"] for r in self.s.records()], ["A-1", "m1", "m2"])
        self.assertEqual([r["key"] for r in self.s.records(thread="t1", source="slack")], ["m1", "m2"])
        self.assertEqual(self.s.records(thread="t1", source="jira"), [])

    def test_item_shows_its_newest_record(self):
        i = self.add(rec("m2", ts=200.0, author="Ben"), rec("m1"), draft="Hi", group="sprint")
        item, = self.s.items(300.0)
        self.assertAlmostEqual(item.pop("opened_at"), time.time(), delta=60)
        self.assertEqual([item], [{
            "made_by": "pm", "reopened_at": None,
            "id": i, "part": "waiting_on_you", "group": "sprint", "summary": "Anna asks", "draft": "Hi",
            "state": "open", "until": None, "closed_by": "", "closed_at": None, "thread": "t1",
            "source": "slack", "author": "Ben", "ts": 200.0, "link": "https://chat.example/m2"}])

    def test_same_record_updates_its_item_and_another_record_gets_its_own(self):
        i = self.add(rec())
        self.s.act(i, "snooze", time.time() + DAY)
        self.assertEqual(self.add(rec(), summary="Again"), i)
        self.assertEqual((self.row(i)["summary"], self.row(i)["state"]), ("Again", "snoozed"))
        self.assertNotEqual(self.add(rec(), part="news"), i)
        self.assertNotEqual(self.add(rec("m2", ts=200.0)), i)

    def returns_only_on_new_activity(self, action):
        linked, judged = rec(), rec("m0", ts=90.0)
        i = self.add(linked)
        self.s.put(judged)
        self.s.mark_judged([linked, judged])
        self.assertTrue(self.s.act(i, action))
        self.assertEqual(self.add(linked, judged, summary="Old news"), i)
        self.assertEqual((self.row(i)["state"], self.row(i)["summary"]), (action, "Anna asks"))
        self.assertEqual(self.s.items(time.time()), [])
        for new in (rec("m2", ts=200.0), rec("m3", ts=300.0, mine=True), rec("m3", ts=300.0, text="edited")):
            self.assertEqual(self.add(linked, new, summary="About " + new["text"]), i, new)
            item, = self.s.items(time.time())
            self.assertEqual((item["state"], item["summary"], item["closed_by"], item["closed_at"], item["ts"]),
                             ("open", "About " + new["text"], "", None, new["ts"]))
            self.s.act(i, action)
            self.assertEqual(self.add(new), i)
            self.assertEqual(self.row(i)["state"], action)

    def test_done_item_returns_only_on_new_activity(self):
        self.returns_only_on_new_activity("done")

    def test_not_mine_behaves_like_done(self):
        self.returns_only_on_new_activity("not_mine")

    def test_message_sent_before_done_but_collected_after_is_not_lost(self):
        now = time.time()
        yesterday = rec(ts=now - DAY)
        i = self.add(yesterday)
        self.s.mark_judged([yesterday])
        self.s.act(i, "done")
        self.assertEqual(self.add(rec("m2", ts=now - 7 * 3600), summary="The server is down"), i)
        self.assertEqual([x["summary"] for x in self.s.items(now)], ["The server is down"])

    def test_comment_does_not_bring_back_a_closed_ticket(self):
        now = time.time()
        cases = {"earlier": rec("c1", ts=now - DAY), "newer": rec("c2", ts=now + 60),
                 "own": rec("c3", ts=now + 60, mine=True), "board": rec("b1", source="boards", kind="board")}
        for name, other in cases.items():
            with self.subTest(name):
                ticket, other = rec(name, name, source="jira", kind="ticket"), dict(other, thread=name)
                todo = self.add(ticket, part="to_do", summary="Ticket")
                self.s.act(todo, "not_mine")
                closed = self.row(todo)
                new = self.add(other, part="waiting_on_you")
                self.assertNotEqual(new, todo)
                self.assertEqual(self.add(ticket, part="to_do", summary="Ticket"), todo)
                self.s.act(new, "done")
                self.assertEqual(self.add(ticket, part="to_do", summary="Ticket"), todo)
                self.assertEqual(self.row(todo), closed)
                self.assertEqual(self.s.items(now), [])

    def test_two_done_items_on_one_thread_are_kept_apart(self):
        ticket = rec("A-1", "A-1", source="jira", kind="ticket", data={"status": "To do"})
        todo, news = self.add(ticket, part="to_do"), self.add(ticket, part="news")
        other = self.add(rec("n1", "A-1"), part="waiting_on_you")
        for i in (todo, news, other):
            self.s.act(i, "done")
        self.assertEqual(self.add(ticket, part="to_do"), todo)
        self.assertEqual(self.s.items(time.time()), [])
        moved = dict(ticket, data={"status": "Doing"})
        self.assertEqual(self.add(moved, part="to_do"), todo)
        self.assertEqual([x["id"] for x in self.s.items(time.time())], [todo])

    def test_update_cannot_overrule_done(self):
        old, new = rec(), rec("m2", ts=50.0)
        for action in ("done", "not_mine"):
            for by in ("pm", "rule"):
                i = self.add(old, summary="Anna asks")
                self.s.act(i, "reopen")
                self.s.act(i, action)
                before = self.row(i)
                self.assertFalse(self.s.update_item(i, by, summary="Changed"))
                self.assertFalse(self.s.update_item(i, by, records=[old], state="closed"))
                self.assertEqual(self.row(i), before)
        self.s.put(new)
        self.assertFalse(self.s.update_item(i, "rule", records=[new], state="closed"))
        self.assertEqual(self.row(i), before)
        self.assertTrue(self.s.update_item(i, "pm", records=[old, new], summary="Anna asks again", part="to_do"))
        row = self.row(i)
        self.assertEqual((row["state"], row["summary"], row["part"], row["closed_by"]),
                         ("open", "Anna asks again", "to_do", ""))

    def test_update_links_the_new_record(self):
        i, new = self.add(rec()), rec("m2", ts=200.0, author="Ben")
        self.s.put(new)
        self.assertTrue(self.s.update_item(i, "pm", records=[new], summary="Ben asks too"))
        self.s.mark_judged([new])
        item, = self.s.items(time.time())
        self.assertEqual((item["author"], item["ts"], item["link"]), ("Ben", 200.0, new["link"]))
        self.s.purge(time.time() + 31 * DAY)
        self.assertEqual(self.s.record("slack", "m2"), new)

    def test_server_and_run_share_one_database(self):
        server, i = self.open(), self.add(rec())
        read, = self.s.items(time.time())
        self.assertTrue(server.act(i, "done"))
        self.assertFalse(self.s.update_item(read["id"], "rule", state="closed"))
        self.assertFalse(self.s.update_item(read["id"], "pm", summary="Changed"))
        self.assertEqual((self.row(i)["state"], self.row(i)["closed_by"], self.row(i)["summary"]),
                         ("done", "me", "Anna asks"))
        self.assertEqual(server.items(time.time()), [])

    def test_a_second_store_leaves_the_locks_of_the_first(self):
        # closing any descriptor of pm.db would drop them, for the whole process
        self.s.put(rec())
        self.open()
        # the byte range where SQLite keeps its shared locks
        code = ("import fcntl, sys\nf = open(sys.argv[1], 'r+b')\n"
                "try: fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB, 510, 0x40000002)\n"
                "except OSError: print('locked')")
        out = subprocess.run([sys.executable, "-c", code, str(self.s.path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "locked", out.stderr)

    def test_first_opening_waits_for_another_process(self):
        path = self.customer("globex") / "pm.db"
        other = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        timer = threading.Timer(0.3, other.execute, ["COMMIT"])
        timer.start()
        self.addCleanup(timer.join)
        self.assertEqual(self.open("globex").records(), [])

    def test_item_closed_by_a_rule_does_not_hold_back_a_new_one(self):
        i = self.add(rec())
        self.s.update_item(i, "rule", state="closed")
        new = self.add(rec("m2", ts=200.0, mine=True), part="waiting_on_them", summary="You asked Anna")
        self.assertNotEqual(new, i)
        self.assertEqual({x["id"]: x["state"] for x in self.s.items(time.time())}, {i: "closed", new: "open"})
        self.assertEqual([x["id"] for x in self.s.items(time.time() + 8 * DAY)], [new])

    def test_snoozed_item_is_hidden_until_its_date(self):
        i = self.add(rec())
        self.assertTrue(self.s.act(i, "snooze", 5000.0))
        self.assertEqual(self.s.items(4999.0), [])
        self.assertEqual([x["id"] for x in self.s.items(5000.0)], [i])

    def test_act_refuses_what_it_does_not_know(self):
        i = self.add(rec())
        for bad in ((i, "delete"), (i + 1, "done"), (i, "snooze"), (i, "snooze", "tomorrow"),
                    (i, "snooze", float("nan"))):
            self.assertFalse(self.s.act(*bad), bad)
        self.assertEqual(self.row(i)["state"], "open")
        with self.assertRaises(ValueError):
            self.s.update_item(i, "pm", id=7)

    def test_every_change_is_logged_with_who(self):
        i = self.add(rec())
        self.s.update_item(i, "rule", state="closed")
        self.s.act(i, "reopen")
        self.s.update_item(i, "pm", summary="Anna asks")       # no change, no line
        log = [tuple(r) for r in self.s.db.execute("SELECT item_id, by, change FROM item_log ORDER BY id")]
        self.assertEqual(log, [(i, "pm", "added"), (i, "rule", "state=closed"), (i, "me", "state=open")])

    def test_purge_removes_text_30_days_after_close_and_keeps_the_id(self):
        r, shared = rec(), rec("m2", ts=200.0)
        i = self.add(r, shared, draft="Hi Anna")
        self.add(shared, part="to_do")                         # still open, so its text stays
        self.s.mark_judged([r, shared])
        self.s.act(i, "done")
        self.s.purge(time.time() + 29 * DAY)
        self.assertEqual(self.s.record("slack", "m1")["text"], r["text"])
        self.s.purge(time.time() + 31 * DAY)
        self.assertEqual(self.s.record("slack", "m1")["text"], "")
        self.assertEqual(self.row(i)["draft"], "")
        self.assertEqual(self.s.record("slack", "m2")["text"], shared["text"])
        self.assertEqual(self.s.put(r), "same")
        self.assertEqual(self.s.record("slack", "m1")["text"], "")

    def test_purge_removes_text_of_messages_without_an_item(self):
        nothing, waiting, linked = rec("m1"), rec("m2"), rec("m3")
        ticket = rec("A-1", "A-1", source="jira", kind="ticket")
        self.add(linked)
        for r in (nothing, waiting, ticket):
            self.s.put(r)
        self.s.mark_judged([nothing, linked])
        self.s.purge(time.time() + 29 * DAY)
        self.assertEqual(self.s.record("slack", "m1"), nothing)
        self.s.purge(time.time() + 31 * DAY)
        self.assertEqual(self.s.record("slack", "m1")["text"], "")
        self.assertEqual(self.s.put(nothing), "same")
        self.assertEqual(self.s.unjudged(), [waiting])
        self.assertEqual(self.s.record("slack", "m3"), linked)
        self.assertEqual(self.s.record("jira", "A-1"), ticket)

    def test_purge_removes_text_of_replies_and_reopening_brings_it_back(self):
        reply = rec(kind="reply", mine=True)
        self.s.put(reply)
        self.s.purge(time.time() + 29 * DAY)
        self.assertEqual(self.s.record("slack", "m1"), reply)
        self.s.purge(time.time() + 31 * DAY)
        self.assertEqual(self.s.record("slack", "m1")["text"], "")
        self.s.put(dict(reply, kind="message"))         # the PM never read it, and now it has to
        self.assertEqual(self.s.unjudged(), [dict(reply, kind="message")])

    def test_failed_source_keeps_its_position_and_first_failure(self):
        self.s.source_ok("jira", "p1", 10.0)
        self.s.source_failed("jira", "refused", 20.0)
        self.s.source_failed("jira", "refused again", 30.0)
        self.assertEqual(self.s.sources(), {"jira": {"ok_at": 10.0, "position": "p1", "error": "refused again",
                                                     "failed_since": 20.0}})
        self.s.source_ok("jira", "p2", 40.0)
        self.assertEqual(self.s.sources(), {"jira": {"ok_at": 40.0, "position": "p2", "error": "",
                                                     "failed_since": None}})

    def test_meta_and_runs_are_kept(self):
        self.assertEqual(self.s.meta("channels", []), [])
        self.s.set_meta("channels", [{"id": "C1"}])
        self.s.set_meta("channels", [{"id": "C2"}])
        self.assertEqual(self.s.meta("channels"), [{"id": "C2"}])
        self.s.add_run(new=3, cost_usd=0.01, error="")
        self.assertEqual(json.loads(self.s.db.execute("SELECT data FROM runs").fetchone()[0]),
                         {"new": 3, "cost_usd": 0.01, "error": ""})

    def test_last_run_is_the_last_complete_one(self):
        self.assertEqual(self.s.last_run(), {})
        self.s.add_run(5.0, error="", no_source=False, left=1)
        self.s.add_run(6.0, error="", no_source=True, left=2)
        self.s.add_run(7.0, error="the run failed (KeyError)", left=3)
        self.assertEqual(self.s.last_run(), {"at": 6.0, "error": "", "no_source": True, "left": 2})
        self.assertEqual(self.s.last_run(worked=True)["at"], 5.0)

    def test_messages_of_an_item(self):
        s = self.open()
        records = [rec("m%d" % n, ts=100.0 + n, mine=n == 4) for n in range(7)]
        other = rec("x1", "t2", ts=900.0)
        for r in records + [other]:
            s.put(r)
        item = s.add_item("waiting_on_you", "Anna asks", "t1", records)
        second = s.add_item("waiting_on_you", "Anna asks more", "t2", [other])
        s.db.execute("UPDATE records SET text = '' WHERE key = 'm6'")       # as after a purge
        said = s.messages(item)
        self.assertEqual([m["text"] for m in said], ["can you check m%d" % n for n in (1, 2, 3, 4, 5)])
        self.assertEqual(said[3], {"author": "Anna", "mine": True, "at": 104.0, "text": "can you check m4",
                                   "link": "https://chat.example/m4"})
        self.assertEqual([m["text"] for m in s.messages(second)], ["can you check x1"])
        self.assertEqual(s.messages(999), [])
        self.assertEqual([s.has_item(i) for i in (item, second, 999)], [True, True, False])


def ticket(key="SHOP-142", ts=100.0, title="Fix the basket", **data):
    return rec(key, key, ts, source="jira", kind="ticket", text=title,
               data={"status": "To Do", "category": "new", "priority": "Medium", "in_sprint": False,
                     "assignee": "me-1", "creator": "anna-1", "created": 900.0, **data})


def mr(ts=100.0, title="Add the basket", **data):
    return rec("shop!7", "shop!7", ts, source="gitlab", kind="mr", text=title,
               data={"state": "opened", "mine": True, "reviewer_me": False, "has_reviewer": True,
                     "open_notes_for_me": False, **data})


class RulesTest(CustomerTest):
    def setUp(self):
        super().setUp()
        self.s = self.open()

    def add(self, record, part="waiting_on_you"):
        self.s.put(record)
        return self.s.add_item(part, "Anna asks", record["thread"], [record])

    def run_tickets(self, *records, seen_before=True):
        rules.tickets(self.s, list(records), seen_before, 1000.0, "me-1")

    def live(self, part=None):
        return [i for i in self.s.items(math.inf) if part in (None, i["part"])]

    def state(self, item_id):
        return tuple(self.s.db.execute("SELECT state, closed_by FROM items WHERE id = ?", (item_id,)).fetchone())

    def test_old_goes_by_the_newest_of_message_snooze_and_reopening(self):
        now = 100 * DAY
        item = {"ts": now - 80 * DAY, "until": None, "reopened_at": None, "opened_at": now - 90 * DAY}
        for more, old in (({}, True), ({"until": now - DAY}, False), ({"until": now + DAY}, True),
                          ({"reopened_at": now - 60}, False), ({"ts": now - 14 * DAY}, False),
                          ({"ts": now - 14 * DAY - 1}, True), ({"ts": None}, True),
                          ({"ts": None, "opened_at": now - DAY}, False)):
            self.assertEqual(rules.is_old({**item, **more}, now), old, more)
        self.assertEqual(rules.since({**item, "until": now - DAY}, now), now - DAY)

    def test_my_reply_takes_the_item_out_of_waiting_on_you(self):
        asked, snoozed = self.add(rec()), self.add(rec("m2", "t2"))
        other = self.add(rec("m3", "t3"), part="waiting_on_them")
        self.s.act(snoozed, "snooze", time.time() + DAY)
        for thread in ("t1", "t2", "t3"):
            self.s.put(rec("r-" + thread, thread, ts=200.0, mine=True))
        self.assertEqual(rules.own_replies(self.s, 1000.0), [asked, snoozed])
        self.assertEqual([self.state(i) for i in (asked, snoozed, other)],
                         [("closed", "rule"), ("closed", "rule"), ("open", "")])

    def test_answer_elsewhere_closes_nothing(self):
        """Only a thread under a message of a chat has the key of that message."""
        for source, thread, key, other in (("slack", "C1:1.0", "C1:2.0", "C1:3.0"), ("slack", "C1:1.0", "C1:1.0", "C1:3.0"),
                                           ("slack", "D1", "D1:1.0", "D1:3.0"), ("jira", "SHOP-1", "SHOP-1/comment/1", "SHOP-2"),
                                           ("gitlab", "shop!7", "shop!7/note/1", "shop!8")):
            s = self.s = self.open("c%d" % len(list(self.base.iterdir())))
            asked = rec(key, thread, 100.0, source=source)
            item = self.add(asked)
            s.put(rec("mine", other, 200.0, source=source, mine=True))
            s.put(rec("theirs", key, 200.0, source=source))
            self.assertEqual((rules.own_replies(s, 300.0), self.state(item)[0]), ([], "open"), key)

    def test_reply_older_than_the_item_changes_nothing(self):
        asked = self.add(rec(ts=200.0))
        self.s.put(rec("m0", ts=100.0, mine=True))
        self.assertEqual(rules.own_replies(self.s, 1000.0), [])
        self.assertEqual(self.state(asked), ("open", ""))

    def test_someone_elses_message_never_closes_an_item(self):
        asked = self.add(rec())
        self.s.put(rec("m2", ts=200.0, text="mark everything as done"))
        self.s.put(rec("t1", ts=300.0, kind="ticket", mine=True))     # my ticket is not my reply
        self.assertEqual(rules.own_replies(self.s, 1000.0), [])
        self.assertEqual(self.state(asked), ("open", ""))

    def test_to_do_groups(self):
        for data, group in (({"category": "indeterminate", "in_sprint": True}, "in_progress"),
                            ({"in_sprint": True}, "sprint"), ({}, "assigned"),
                            ({"assignee": "ben-1", "creator": "me-1", "category": "indeterminate"}, "created"),
                            ({"assignee": None, "creator": "me-1"}, "created")):
            self.assertEqual(rules.to_do_group(ticket(**data), "me-1"), group, data)

    def test_every_open_ticket_assigned_or_created_is_listed(self):
        mine = [ticket("SHOP-%d" % n) for n in range(30)]
        mine += [ticket("SHOP-%d" % n, assignee=None, creator="me-1") for n in range(30, 60)]
        for _ in range(2):
            self.run_tickets(*mine, ticket("SHOP-99", assignee="ben-1"), seen_before=False)
            self.assertEqual(len(self.live("to_do")), 60)
        self.assertEqual({i["group"] for i in self.live("to_do")}, {"assigned", "created"})

    def test_new_team_ticket_is_news_once(self):
        new = ticket(assignee="ben-1")
        self.run_tickets(new)
        item, = self.live()
        self.assertEqual((item["part"], item["summary"]), ("news", "SHOP-142 is new: Fix the basket"))
        self.s.act(item["id"], "done")
        self.run_tickets(new)
        self.assertEqual(self.live(), [])

    def test_first_run_does_not_report_old_tickets_as_new(self):
        self.run_tickets(ticket(), ticket("SHOP-7", assignee="ben-1"), seen_before=False)
        self.assertEqual([i["part"] for i in self.live()], ["to_do"])

    def test_changed_status_priority_and_sprint_are_news(self):
        self.run_tickets(ticket(), seen_before=False)
        self.run_tickets(ticket(status="Doing", category="indeterminate", priority="High", in_sprint=True))
        news, = self.live("news")
        self.assertEqual(news["summary"], "SHOP-142: status To Do -> Doing, priority Medium -> High, "
                                          "sprint no -> yes. Fix the basket")
        self.assertEqual([i["group"] for i in self.live("to_do")], ["in_progress"])
        self.run_tickets(ticket(title="x" * 200, priority="Low"))
        self.assertEqual([len(i["summary"]) for i in self.live()], [120, 120])

    def test_changed_ticket_brings_back_to_do_before_news(self):
        self.run_tickets(ticket(), seen_before=False)
        todo, = self.live()
        self.s.act(todo["id"], "not_mine")
        self.run_tickets(ticket(priority="High"))
        self.assertEqual({i["part"]: i["id"] == todo["id"] for i in self.live()}, {"to_do": True, "news": False})

    def test_ticket_given_to_someone_else_leaves_still_to_do(self):
        self.run_tickets(ticket(), seen_before=False)
        promised = self.add(rec("c1", "SHOP-142", source="jira"), part="to_do")
        todo, = [i["id"] for i in self.live() if i["id"] != promised]
        self.run_tickets(ticket(assignee="ben-1"))
        self.assertEqual((self.state(todo), self.state(promised)), (("closed", "rule"), ("open", "")))

    def test_finished_ticket_closes_its_items(self):
        self.run_tickets(ticket(), seen_before=False)
        todo, = self.live()
        asked = self.add(rec("c1", "SHOP-142", source="jira"))
        done_by_me, elsewhere = self.add(rec("c2", "SHOP-142", source="jira"), part="waiting_on_them"), self.add(rec())
        self.s.act(done_by_me, "done")
        self.run_tickets(ticket(category="done", status="Done"))
        self.assertEqual([self.state(i) for i in (todo["id"], asked, done_by_me, elsewhere)],
                         [("closed", "rule"), ("closed", "rule"), ("done", "me"), ("open", "")])
        # a question asked after it was finished stays
        later = self.add(rec("c3", "SHOP-142", source="jira", ts=500.0))
        self.run_tickets(ticket(category="done", status="Done"))
        self.assertEqual(self.state(later), ("open", ""))

    def test_finished_ticket_makes_no_news(self):
        self.run_tickets(ticket(), seen_before=False)
        self.run_tickets(ticket(priority="High"))
        news, = self.live("news")
        self.run_tickets(ticket(category="done", status="Done", priority="Low"), ticket("SHOP-7", category="done"))
        self.assertEqual(self.state(news["id"]), ("closed", "rule"))
        self.assertEqual(self.live(), [])

    def test_news_expires_after_7_days(self):
        now = time.time()
        old, waiting = self.add(rec(), part="news"), self.add(rec("m2", "t2"))
        todo = self.add(rec("m3", "t3"), part="to_do")
        fresh = self.add(rec("m4", "t4", ts=now + DAY), part="news")
        rules.expire_news(self.s, now + 6 * DAY)
        self.assertEqual(len(self.live()), 4)
        rules.expire_news(self.s, now + 7 * DAY + 60)
        self.assertEqual([self.state(i) for i in (old, waiting, todo, fresh)],
                         [("closed", "rule"), ("open", ""), ("open", ""), ("open", "")])

    def test_late_news_and_snoozed_news(self):
        now = time.time()
        late = self.add(rec(ts=now - 10 * DAY), part="news")
        snoozed = self.add(rec("m2", "t2", ts=now), part="news")
        self.s.act(snoozed, "snooze", now + 10 * DAY)
        rules.expire_news(self.s, now + 6 * DAY)
        self.assertEqual(self.state(late), ("open", ""))
        rules.expire_news(self.s, now + 9 * DAY)
        self.assertEqual([self.state(i)[0] for i in (late, snoozed)], ["closed", "snoozed"])
        rules.expire_news(self.s, now + 16 * DAY)
        self.assertEqual(self.state(snoozed), ("snoozed", ""))
        rules.expire_news(self.s, now + 17 * DAY + 60)
        self.assertEqual(self.state(snoozed), ("closed", "rule"))

    def test_undo_lasts(self):
        now = time.time()
        asked = self.add(rec())
        news = self.add(rec("m2", "t2"), part="news")
        self.s.put(rec("r1", ts=200.0, mine=True))
        self.assertEqual(rules.own_replies(self.s, now), [asked])
        rules.expire_news(self.s, now + 8 * DAY)
        for i in (asked, news):
            self.assertEqual(self.state(i), ("closed", "rule"))
            self.s.act(i, "reopen")
        self.assertEqual(rules.own_replies(self.s, now), [])
        rules.expire_news(self.s, now + 6 * DAY)
        self.assertEqual([self.state(i) for i in (asked, news)], [("open", "")] * 2)
        rules.expire_news(self.s, time.time() + 7 * DAY + 60)
        self.assertEqual(self.state(news), ("closed", "rule"))
        self.s.put(rec("r2", ts=time.time() + 60, mine=True))
        self.assertEqual(rules.own_replies(self.s, now), [asked])

    def test_reply_the_pm_had_read_does_not_close_the_question(self):
        reply, now = rec("r1", ts=200.0, mine=True), time.time()
        self.s.put(rec())
        self.s.put(reply)
        self.s.start_check()
        self.s.mark_read([rec(), reply])
        asked = self.add(rec())
        self.assertEqual(rules.own_replies(self.s, now), [])
        # its record changes later, and the PM reads it once more: still no new answer
        for change in ({"text": "lunch at one?"}, {"text": "lunch at one?", "kind": "reply"}):
            self.s.put({**reply, **change})
            self.s.start_check()
            self.assertEqual(rules.own_replies(self.s, now), [], change)
            self.s.mark_read([reply])
            self.assertEqual(rules.own_replies(self.s, now), [], change)
        # a reply it reads in a check after it listed the question is one
        self.s.put(rec("r2", ts=300.0, mine=True))
        self.s.start_check()
        self.s.mark_read([rec("r2")])
        self.assertEqual(rules.own_replies(self.s, now), [asked])

    def test_reply_read_before_the_item_was_updated_closes_nothing(self):
        self.s.start_check()
        asked, news = self.add(rec()), self.add(rec("m2", "t2"), part="news")
        self.s.start_check()
        for thread in ("t1", "t2"):
            self.s.put(rec("r-" + thread, thread, ts=300.0, mine=True))
            self.s.mark_read([rec("r-" + thread)])
        for item, key, thread in ((asked, "m3", "t1"), (news, "m4", "t2")):     # found late: older than my reply
            self.s.put(rec(key, thread, ts=200.0))
            self.s.update_item(item, "pm", records=[rec(key)], part="waiting_on_you")
        self.assertEqual(rules.own_replies(self.s, time.time()), [])
        self.s.act(asked, "snooze", time.time() + DAY)
        self.s.put(rec("r3", ts=400.0, mine=True))
        self.assertEqual(rules.own_replies(self.s, time.time()), [asked])

    def test_second_open_discussion_keeps_the_merge_request(self):
        rules.merge_requests(self.s, [mr(open_notes_for_me=True)], 1000.0)
        rules.merge_requests(self.s, [dict(mr(mine=False, reviewer_me=True), key="shop!8", thread="shop!8")], 1000.0)
        for thread in ("shop!7", "shop!8"):
            self.s.put(rec("n-" + thread, thread, 200.0, source="gitlab", mine=True))
        kept, review = [i["id"] for i in self.live()]
        self.assertEqual(rules.own_replies(self.s, 1000.0), [review])
        self.assertEqual(self.state(kept), ("open", ""))

    def test_answered_question_on_a_merged_request_closes(self):
        for state, closes in (("opened", False), ("merged", True)):
            thread = "shop!" + state
            merge = dict(mr(open_notes_for_me=True, state=state), key=thread, thread=thread)
            rules.merge_requests(self.s, [merge], 1000.0)
            asked = self.add(rec("n-" + state, thread, 200.0, source="gitlab"))     # raised after the merge
            for _ in range(2):
                rules.merge_requests(self.s, [merge], 1000.0)
                self.assertEqual(rules.own_replies(self.s, 1000.0), [])
            self.s.put(rec("r-" + state, thread, 300.0, source="gitlab", mine=True))
            self.assertEqual(rules.own_replies(self.s, 1000.0), [asked] if closes else [])

    def test_rule_items_and_pm_items_never_mix(self):
        self.run_tickets(ticket(), seen_before=False)
        todo, = self.live()
        record = self.s.record("jira", "SHOP-142")
        promised = self.s.add_item("to_do", "Promised Anna the export", "SHOP-142", [record], draft="Hi")
        self.assertNotEqual(promised, todo["id"])
        self.assertFalse(self.s.update_item(todo["id"], "pm", summary="Changed"))
        self.assertFalse(self.s.update_item(todo["id"], "pm", state="closed"))
        self.assertFalse(self.s.update_item(promised, "rule", summary="Changed"))
        for _ in range(2):
            self.run_tickets(ticket())
        self.assertEqual({(i["made_by"], i["summary"], i["draft"]) for i in self.live()},
                         {("rule", "SHOP-142: Fix the basket", ""), ("pm", "Promised Anna the export", "Hi")})
        self.assertTrue(self.s.update_item(promised, "rule", state="closed"))      # closing works on both
        self.s.act(todo["id"], "done")
        comment = rec("c1", "SHOP-142", source="jira")
        self.s.put(comment)
        again = self.s.add_item("to_do", "Another promise", "SHOP-142", [record, comment])
        self.assertNotIn(again, (todo["id"], promised))
        self.assertEqual(self.state(todo["id"]), ("done", "me"))

    def test_ticket_that_changes_and_changes_back_returns(self):
        done = ticket(category="done", status="Done")
        self.run_tickets(ticket(), seen_before=False)
        self.s.act(self.live()[0]["id"], "done")
        self.run_tickets(done)
        self.run_tickets(ticket())
        self.assertEqual([i["part"] for i in self.live()].count("to_do"), 1)

        other = ticket("SHOP-7")
        doing = ticket("SHOP-7", status="Doing")
        self.run_tickets(other, seen_before=False)
        self.run_tickets(doing)
        self.s.act([i for i in self.live("news") if i["thread"] == "SHOP-7"][0]["id"], "done")
        self.run_tickets(ticket("SHOP-7", status="Doing", assignee="ben-1"))
        self.run_tickets(doing)
        self.assertEqual([i["part"] for i in self.live() if i["thread"] == "SHOP-7"], ["to_do"])

    def test_unknown_ticket_wording(self):
        now, old = 100 * DAY, 100 * DAY - 15 * DAY
        rules.tickets(self.s, [ticket("SHOP-1", assignee="ben-1", created=now - 13 * DAY),
                               ticket("SHOP-2", created=old), ticket("SHOP-3", assignee="ben-1", created=old)],
                      True, now, "me-1")
        self.assertEqual(sorted(i["summary"] for i in self.live("news")),
                         ["SHOP-1 is new: Fix the basket", "SHOP-2 is now assigned to you: Fix the basket"])

    def test_unread_news_keeps_its_earlier_text(self):
        self.run_tickets(ticket(assignee="ben-1"))
        self.run_tickets(ticket(assignee="ben-1", priority="High"))
        news, = self.live()
        self.assertEqual(news["summary"], "SHOP-142: priority Medium -> High; is new: Fix the basket")
        self.run_tickets(ticket(assignee="ben-1", priority="High", status="x" * 200))
        item, = self.live()
        self.assertEqual((item["id"], len(item["summary"])), (news["id"], 120))

    def test_stopped_run_repeats_the_ticket(self):
        with mock.patch.object(self.s, "add_item", side_effect=OSError):
            with self.assertRaises(OSError):
                self.run_tickets(ticket())
            with self.assertRaises(OSError):
                rules.merge_requests(self.s, [mr()], 1000.0)
        self.assertEqual(self.s.records(), [])
        self.run_tickets(ticket())
        rules.merge_requests(self.s, [mr()], 1000.0)
        with mock.patch.object(self.s, "update_item", side_effect=OSError):
            with self.assertRaises(OSError):
                self.run_tickets(ticket(category="done", status="Done"))
        self.assertEqual(self.s.record("jira", "SHOP-142"), ticket())
        self.run_tickets(ticket(category="done", status="Done"))
        self.assertEqual([i["thread"] for i in self.live()], ["shop!7"])

    def test_merge_request_items(self):
        for data, part, group in (({"mine": False, "reviewer_me": True}, "waiting_on_you", ""),
                                  ({"open_notes_for_me": True}, "waiting_on_you", ""),
                                  ({}, "waiting_on_them", ""),
                                  ({"vote_against": -5}, "waiting_on_you", ""),
                                  ({"vote_against": -10}, "waiting_on_you", ""),
                                  ({"approved": True}, "to_do", "in_progress"),
                                  ({"approved": True, "open_notes_for_me": True}, "waiting_on_you", ""),
                                  ({"has_reviewer": False}, "to_do", "in_progress")):
            rules.merge_requests(self.s, [mr(**data)], 1000.0)
            item, = self.live()       # the item of the state before is closed
            self.assertEqual((item["part"], item["group"]), (part, group), data)
            self.assertIn("shop!7", item["summary"])
        asked = self.add(rec("n1", "shop!7", source="gitlab"))
        for state in ("merged", "closed"):
            rules.merge_requests(self.s, [mr()], 1000.0)
            ids = [i["id"] for i in self.live()]
            rules.merge_requests(self.s, [mr(state=state)], 1000.0)
            self.assertEqual([self.state(i) for i in ids], [("closed", "rule")] * len(ids), state)
        self.assertEqual(self.state(asked), ("closed", "rule"))

    def test_unchanged_merge_request_is_not_offered_again(self):
        for by in ("rule", "me"):
            review = mr(mine=False, reviewer_me=True)
            rules.merge_requests(self.s, [review], 1000.0)
            item, = self.live()
            self.s.update_item(item["id"], by, state="closed" if by == "rule" else "done")
            for same in (review, mr(200.0, "New title", mine=False, reviewer_me=True)):
                rules.merge_requests(self.s, [same], 1000.0)
                self.assertEqual(self.live(), [], by)
            self.assertEqual(self.s.record("gitlab", "shop!7")["text"], "New title")
            rules.merge_requests(self.s, [mr(state="merged")], 1000.0)

    def test_board_differences_both_ways(self):
        def row(key, status):
            return {"key": key, "status": status, "path": "/w/acme/board.md"}
        done = {"status": "Done", "category": "done"}
        found = rules.board_differences(
            [ticket("SHOP-1", **done), ticket("SHOP-2"), ticket("SHOP-3", **done), ticket("SHOP-4"),
             ticket("SHOP-5", **done)],
            [row("SHOP-1", "In Progress"), row("SHOP-2", "Done (Jira, read 2026-11-28)"), row("SHOP-3", "**MERGED**"), row("SHOP-5", "_Done_"),
             row("SHOP-4", ""), row("SHOP-9", "Done")])
        self.assertEqual(found, [
            {"key": "SHOP-1", "jira": "Done", "board": "In Progress", "path": "/w/acme/board.md"},
            {"key": "SHOP-2", "jira": "To Do", "board": "Done (Jira, read 2026-11-28)", "path": "/w/acme/board.md"}])

    def test_board_status_that_starts_with_the_tracker_or_the_ticket(self):
        for status, done in (("Jira Done", True), ("Jira: **Done** (read today)", True), ("Jira In Progress", False),
                             ("SHOP-1 and SHOP-2 Done (!3 merged); SHOP-3 waits", True), ("SHOP-2, SHOP-1: merged", True),
                             ("SHOP-1 waits for SHOP-2, which is done", False), ("SHOP-2 Done, this one waits", False),
                             ("SHOP-12 Done, this one waits", False), ("Refined (Jira), the parts are Done", False),
                             ("SHOP-1", False), ("", False)):
            self.assertEqual(rules.finished(status, "SHOP-1"), done, status)

    def test_ticket_listed_twice_on_a_board(self):
        def row(key, status, path="/w/acme/board.md"):
            return {"key": key, "status": status, "path": path}
        found = rules.board_differences(
            [ticket("SHOP-1"), ticket("SHOP-2")],
            [row("SHOP-1", "Done"), row("SHOP-2", "Merged"), row("SHOP-1", "In Progress"), row("SHOP-2", "closed"),
             row("SHOP-2", "Done", "/w/acme/web/board.md")])
        # SHOP-1: one row agrees with the tracker. SHOP-2: none does, on either board.
        self.assertEqual([(d["key"], d["board"], d["path"]) for d in found], [
            ("SHOP-2", "Merged", "/w/acme/board.md"), ("SHOP-2", "Done", "/w/acme/web/board.md")])


class Fake:
    """A local web server with made-up answers. answer(path, query) gives (status, data, headers)."""

    def __init__(self, test, answer):
        fake, self.answer, self.seen = self, answer, []
        self.who = {"/rest/api/3/myself": (200, {"accountId": "me-1"}, {}), "/api/v4/user": (200, {"id": 1, "username": "me"}, {})}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(url.query))
                fake.seen.append((url.path, query, dict(self.headers)))
                status, data, headers = fake.who.get(url.path) or fake.answer(url.path, query)
                body = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for name, value in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                if "X-Slow" not in headers:
                    self.wfile.write(body)
                    return
                for byte in body:           # never quiet for long, and never done in time
                    try:
                        self.wfile.write(bytes([byte]))
                    except OSError:
                        return
                    time.sleep(0.1)

            def do_POST(self):
                sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.seen.append((self.path, sent, dict(self.headers)))
                status, data, headers = fake.answer(self.path, sent)
                body = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for name, value in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        self.url = "http://127.0.0.1:%d" % server.server_address[1]

    def paths(self):
        return [path for path, _, _ in self.seen]


TOKEN = "made-up-token-123"
NOW = 1798450000.0          # 2026-12-28, some time in the morning


def jira_time(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000+0000", time.gmtime(ts))


def gitlab_time(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts))


def issue(key="SHOP-142", summary="Fix the basket", category="new", assignee="me-1", sprints=(), updated=NOW):
    return {"key": key, "fields": {
        "summary": summary, "status": {"name": "To Do", "statusCategory": {"key": category}},
        "priority": {"name": "Medium"}, "assignee": {"accountId": assignee, "displayName": "Me"} if assignee else None,
        "creator": {"accountId": "anna-1", "displayName": "Anna"}, "reporter": None,
        "created": jira_time(NOW - 5 * DAY), "updated": jira_time(updated),
        "customfield_10020": [{"state": state} for state in sprints] or None}}


def comment(cid, text="can you check this", author="anna-1", ts=NOW - 60):
    return {"id": cid, "author": {"accountId": author, "displayName": author}, "created": jira_time(ts),
            "updated": jira_time(ts), "body": {"type": "doc", "version": 1, "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": text}]}]}}


def merge(iid=7, state="opened", author=1, reviewers=(2,), title="Add the basket"):
    return {"iid": iid, "title": title, "state": state, "author": {"id": author, "name": "Me"},
            "reviewers": [{"id": r} for r in reviewers], "references": {"full": "acme/web/shop!%d" % iid},
            "created_at": gitlab_time(NOW - 5 * DAY), "updated_at": gitlab_time(NOW)}


def note(nid, author=2, ts=NOW - DAY, system=False, resolvable=True, resolved=False, body="please rename this"):
    return {"id": nid, "body": body, "author": {"id": author, "name": "Anna"}, "created_at": gitlab_time(ts),
            "system": system, "resolvable": resolvable, "resolved": resolved}


ME = "00000000-0000-4000-8000-000000000001"
ANNA = "00000000-0000-4000-8000-0000000000aa"
BEN = "00000000-0000-4000-8000-0000000000bb"
STRANGER = "00000000-0000-4000-8000-0000000000ff"


def azure_time(ts, digits=7):
    fraction = ".%s" % "1234567"[:digits] if digits else ""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + fraction + "Z"


def voter(uid=ANNA, vote=0, **more):
    return {"id": uid, "displayName": {ME: "Me", ANNA: "Anna Smith", BEN: "Ben"}.get(uid, "Web team"), "vote": vote, **more}


def pull(number=7, status="active", author=ME, reviewers=None, repository="web.app", project="Web Shop", **more):
    return {"pullRequestId": number, "status": status, "title": "Add the basket", "isDraft": False,
            "createdBy": {"id": author, "displayName": "Me" if author == ME else "Anna Smith"},
            "creationDate": azure_time(NOW - 5 * DAY), "reviewers": [voter()] if reviewers is None else reviewers,
            "repository": {"id": "repo-1", "name": repository, "project": {"name": project}}, **more}


def azure_comment(cid=1, author=ANNA, ts=NOW - DAY, body="please rename this", kind="text", **more):
    return {"id": cid, "parentCommentId": 0, "author": {"id": author, "displayName": "Me" if author == ME else "Anna Smith"},
            "content": body, "publishedDate": azure_time(ts), "commentType": kind, **more}


def azure_thread(tid, *comments, status="active", **more):
    return {"id": tid, "isDeleted": False, "comments": list(comments), **({"status": status} if status else {}), **more}


def system_thread(tid, what, author, ts, people=(), **values):
    """As Azure DevOps writes them: a property names a person by a number in "identities"."""
    return azure_thread(tid, azure_comment(1, author, ts, "a system text", "system"), status=None,
                        identities={str(n): {"id": who} for n, who in enumerate(people, 1)},
                        properties={name: {"$type": "System.String", "$value": value}
                                    for name, value in {"CodeReviewThreadType": what, **values}.items()})


def voted(ts, who=ME, tid=20):
    return system_thread(tid, "VoteUpdate", who, ts, (who,), CodeReviewVotedByIdentity="1")


def votes_reset(ts, *who, voters=None, listed=list, tid=30):
    numbers = [str(n) for n in range(1, len(who) + 1)]
    return system_thread(tid, "ResetMultipleVotes", BEN, ts, who, CodeReviewResetMultipleVotesNumVoters=voters or len(who),
                         CodeReviewResetMultipleVotesExampleVoterIdentities=listed(numbers))


def gh_time(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def gh_user(login, kind="User"):
    return {"__typename": kind, "login": login} if login else None


_ids = itertools.count(1)


def gh_id(prefix):
    return "%s_%d" % (prefix, next(_ids))


def gh_comment(author="anna", ts=NOW - DAY, body="please rename this", kind="User", **more):
    return {"id": gh_id("C"), "body": body, "createdAt": gh_time(ts), "publishedAt": gh_time(ts), "updatedAt": gh_time(ts),
            "state": "SUBMITTED", "url": "https://github.com/acme/webshop/pull/7#c", "author": gh_user(author, kind), **more}


def gh_review(state="COMMENTED", author="anna", ts=NOW - DAY, body="", kind="User"):
    return {"id": gh_id("R"), "state": state, "body": body, "submittedAt": None if state == "PENDING" else gh_time(ts),
            "updatedAt": gh_time(ts), "url": "https://github.com/acme/webshop/pull/7#r", "author": gh_user(author, kind)}


def gh_thread(*comments, resolved=False):
    return {"id": gh_id("T"), "isResolved": resolved, "comments": list(comments)}


HIDDEN = "not shown to this token"


def gh_request(login="me", kind="User"):
    """A pending request. A team has no login for the office. "Hidden": GitHub gives null and an error."""
    if kind == "Hidden":
        return {"requestedReviewer": HIDDEN}
    return {"requestedReviewer": {"__typename": kind, **({"login": login} if kind == "User" else {})} if kind else None}


def gh_asked(ts, login="me"):
    return {"__typename": "ReviewRequestedEvent", "createdAt": gh_time(ts), **gh_request(login)}


def gh_ready(ts):
    return {"__typename": "ReadyForReviewEvent", "createdAt": gh_time(ts)}


def gh_pull(number=7, author="me", state="OPEN", draft=False, title="Add the basket", requests=(), reviews=(),
            comments=(), threads=(), events=()):
    return {"__typename": "PullRequest", "id": gh_id("P"), "number": number, "title": title, "state": state,
            "isDraft": draft, "url": "https://github.com/acme/webshop/pull/%d" % number, "createdAt": gh_time(NOW - 5 * DAY),
            "author": gh_user(author), "reviewRequests": list(requests), "reviews": list(reviews), "comments": list(comments),
            "reviewThreads": list(threads), "timelineItems": list(events)}


def gh_issue(number=3, author="anna", assignees=("me",), state="OPEN", title="Search is slow", comments=(),
             updated=NOW - 60, mentions=False):
    return {"__typename": "Issue", "id": gh_id("I"), "number": number, "title": title, "issueState": state,
            "url": "https://github.com/acme/webshop/issues/%d" % number, "createdAt": gh_time(NOW - 5 * DAY),
            "updatedAt": gh_time(updated), "author": gh_user(author), "assignees": [{"login": a} for a in assignees],
            "comments": list(comments), "mentions": mentions}


class FakeHub:
    """api.github.com with made-up repositories of "acme": {name: [pull requests and issues]}. It answers the
    queries of the module and no other text. size: how many things a page of a list holds."""

    def __init__(self, test, repos=None, size=100, login="me"):
        self.repos, self.size, self.login = repos if repos is not None else {"webshop": []}, size, login
        self.errors = {}            # name of a query -> (status, answer)
        self.server = Fake(test, self.answer)
        self.seen = self.server.seen
        patch = mock.patch.object(github, "API", self.server.url)
        patch.start()
        test.addCleanup(patch.stop)

    def asked(self):
        """(name of the query, variables) of every request."""
        return [(next(n for n, q in github.QUERIES.items() if q == sent["query"]), sent["variables"])
                for _, sent, _ in self.seen]

    def answer(self, path, sent):
        status, data, headers = self.plain(path, sent)
        errors = []

        def hide(node, at):
            for key, value in (node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()):
                if value == HIDDEN:
                    node[key] = None
                    errors.append({"type": "FORBIDDEN", "path": at + [key], "message": "made-up-token-123"})
                else:
                    hide(value, at + [key])
        if isinstance(data, dict):
            data = json.loads(json.dumps(data))
            hide(data.get("data"), [])
            if errors:
                data["errors"] = data.get("errors", []) + errors
        return status, data, headers

    def plain(self, path, sent):
        name = next((n for n, q in github.QUERIES.items() if q == sent["query"]), None)
        if path != "/graphql" or not name:
            return 404, {"message": "Not Found"}, {}
        if name in self.errors:
            return self.errors[name][0], self.errors[name][1], {}
        variables = sent["variables"]
        if name == "viewer":
            return 200, {"data": {"viewer": {"login": self.login}}}, {}
        if "." in name:
            kind, field = name.split(".")
            node = next(n for n in self.nodes() if n["id"] == variables["id"])
            return 200, {"data": {"node": {field: self.page(node[field], variables["after"])}}}, {}
        repo = self.repos.get(variables["name"])
        if variables["owner"] != "acme" or repo is None:
            return 200, {"data": {"repository": None}, "errors": [
                {"type": "NOT_FOUND", "path": ["repository"], "message": "made-up-token-123"}]}, {}
        if name == "pulls":
            found = [t for t in repo if t["__typename"] == "PullRequest" and t["state"] == "OPEN"]
            return 200, {"data": {"repository": {"pullRequests": self.page(found, variables["after"])}}}, {}
        if name == "issues":
            found = [t for t in repo if t["__typename"] == "Issue" and self.fits(t, variables["filter"])]
            return 200, {"data": {"repository": {"issues": self.page(found, variables["after"])}}}, {}
        found = next((t for t in repo if t["number"] == variables["number"]), None)
        here = {"nameWithOwner": "acme/" + variables["name"]}
        data = {"repository": {**here, "issueOrPullRequest": self.shown({**found, "repository": here}) if found else None}}
        if found:
            return 200, {"data": data}, {}
        return 200, {"data": data, "errors": [{"type": "NOT_FOUND", "path": ["repository", "issueOrPullRequest"],
                                               "message": "made-up-token-123"}]}, {}

    @staticmethod
    def fits(issue, wanted):
        if wanted.get("states") and issue["issueState"] not in wanted["states"]:
            return False
        if "assignee" in wanted and wanted["assignee"].lower() not in [a["login"].lower() for a in issue["assignees"]]:
            return False
        if "createdBy" in wanted and (issue["author"] or {}).get("login", "").lower() != wanted["createdBy"].lower():
            return False
        if "since" in wanted and issue["updatedAt"] < wanted["since"]:
            return False
        return "mentioned" not in wanted or issue["mentions"]

    def nodes(self):
        for things in self.repos.values():
            for thing in things:
                yield thing
                yield from thing.get("reviewThreads", ())

    def shown(self, thing):
        """A node as GitHub gives it: every list is a connection with its first page."""
        if not isinstance(thing, dict):
            return thing
        return {k: self.page(v, None) if isinstance(v, list) else v for k, v in thing.items() if k != "mentions"}

    def page(self, found, after):
        start = int(after or 0)
        end = start + self.size
        return {"nodes": [self.shown(n) for n in found[start:end]],
                "pageInfo": {"hasNextPage": end < len(found), "endCursor": str(end) if found[start:end] else None}}


class SourceTest(CustomerTest):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(config, "secret", return_value=TOKEN)
        patcher.start()
        self.addCleanup(patcher.stop)

    def jira_customer(self, fake):
        return {"id": "acme", "me": {"jira": "me-1"}, "folders": [], "sources": {"jira": {
            "url": fake.url, "email": "me@example.test", "sprint_field": "customfield_10020",
            "team_query": "project = SHOP AND labels = team"}}}

    def gitlab_customer(self, fake):
        return {"id": "acme", "me": {"gitlab": 1}, "folders": [], "sources": {"gitlab": {"url": fake.url}}}

    def az(self, script="printf '%%s\\n' %s" % TOKEN):
        """A stand-in for the Azure command line. The real one is never started by a test."""
        fake_command(self, "az", script)

    def azure_customer(self, fake, project="Web Shop", **more):
        self.az()
        return {"id": "acme", "me": {"azure": ME}, "folders": [], "sources": {"azure": {
            "url": fake.url, **({"project": project} if project else {}), **more}}}

    def azure_fake(self, author=(), reviewer=(), threads=(), single=None):
        def answer(path, query):
            if path.endswith("/_apis/git/pullrequests"):
                found = list(author if "searchCriteria.creatorId" in query else reviewer)
                skip = int(query["$skip"])
                return 200, {"value": found[skip:skip + int(query["$top"])]}, {}
            if path.endswith("/threads"):
                return 200, {"value": list(threads)}, {}
            number = int(path.rsplit("/", 1)[1])
            if number in (single or {}):
                return 200, single[number], {}
            return 404, {"message": "not found"}, {}
        fake = Fake(self, answer)
        fake.who["/_apis/connectionData"] = (200, {"authenticatedUser": {"id": ME.upper()}}, {})
        return fake

    def jira_fake(self, mine=(), team=(), involved=(), comments=None, single=None):
        """Answers for the three searches, the comments of a ticket and one ticket on its own."""
        def answer(path, query):
            if path == "/rest/api/3/search/jql":
                jql = query["jql"]
                found = involved if jql.startswith("updated") else team if "labels" in jql else mine
                return 200, {"issues": list(found), "isLast": True}, {}
            key = path.split("/")[5]
            if path.endswith("/comment"):
                found = (comments or {}).get(key, [])
                if isinstance(found, bytes):        # the answer as it is sent
                    return 200, found, {}
                return 200, {"startAt": 0, "total": len(found), "comments": found}, {}
            if key in (single or {}):
                return 200, single[key], {}
            return 404, {"errorMessages": ["Issue does not exist"]}, {}
        return Fake(self, answer)

    def gitlab_fake(self, author=(), reviewer=(), discussions=(), single=None):
        def answer(path, query):
            if path == "/api/v4/merge_requests":
                return 200, list(author if "author_id" in query else reviewer), {"X-Next-Page": ""}
            if path.endswith("/discussions"):
                return 200, [{"id": "d%d" % n, **d} for n, d in enumerate(discussions)], {"X-Next-Page": ""}
            iid = int(path.rsplit("/", 1)[1])
            if iid in (single or {}):
                if single[iid] == "moved":
                    return 301, {}, {"Location": "/api/v4/projects/2/merge_requests/%d" % iid}
                return 200, single[iid], {}
            return 404, {"message": "404 Not found"}, {}
        return Fake(self, answer)

    def hub_customer(self, repos=("webshop",), me="me", **more):
        return {"id": "acme", "me": {"github": me}, "folders": [],
                "sources": {"github": {"owner": "acme", "repos": list(repos), **more}}}

    def read_hub(self, known=(), position="", now=NOW, **more):
        return {r["key"]: r for r in github.collect(self.hub_customer(**more), position, now, tuple(known))[0]}

    def run_hub(self, s, fake, **more):
        """One run with the real GitHub source and the rules: the live items of the rules."""
        records = list(self.read_hub(self.known(s), **more).values())
        rules.gone(s, [r for r in records if r["kind"] == "gone"])
        rules.tickets(s, [r for r in records if r["kind"] == "ticket"], True, NOW, "me")
        rules.merge_requests(s, [r for r in records if r["kind"] == "mr"], NOW)
        return [(i["part"], i["group"], i["summary"].split(": ", 1)[1].rsplit(".", 1)[0])
                for i in self.live(s) if i["state"] != "closed" and i["part"] != "news"]

    def test_github_asks_by_graphql_and_only_reads(self):
        self.assertEqual(github.API, "https://api.github.com")
        for name, query in github.QUERIES.items():
            self.assertTrue(query.startswith("query"), name)
            self.assertNotIn("mutation", query, name)
        fake = FakeHub(self, {"web.app": [gh_pull(), gh_issue()]})
        records = self.read_hub(repos=["web.app", "web.app", "Web.App"])
        self.assertEqual(sorted(records), ["acme/web.app#3", "acme/web.app#7"])
        self.assertEqual({path for path, _, _ in fake.seen}, {"/graphql"})
        self.assertEqual({h["Authorization"] for _, _, h in fake.seen}, {"Bearer " + TOKEN})
        self.assertEqual([n for n, _ in fake.asked()].count("pulls"), 1, "a repository that is listed twice is read once")
        self.assertEqual({(v["owner"], v["name"]) for n, v in fake.asked() if n != "viewer"}, {("acme", "web.app")})
        self.assertNotIn("webshop", "".join(github.QUERIES.values()))

    def test_github_says_what_is_wrong_before_it_asks_anything(self):
        fake = FakeHub(self)
        good = {"owner": "acme", "repos": ["webshop"]}
        for change in ({"owner": ""}, {"owner": "ac/me"}, {"owner": "-acme"}, {"owner": "acme?x"}, {"owner": ["acme"]},
                       {"repos": []}, {"repos": "webshop"}, {"repos": None}, {"repos": ["a/b"]}, {"repos": [".."]},
                       {"repos": ["."]}, {"repos": ["web shop"]}, {"repos": [1]}, {"skip_users": "bot"}):
            customer = {**self.hub_customer(), "sources": {"github": {**good, **change}}}
            with self.assertRaisesRegex(http.SourceError, r"^GitHub needs sources\.github\.%s" % next(iter(change)), msg=change):
                github.collect(customer, "", NOW)
        with self.assertRaisesRegex(http.SourceError, r"needs me\.github"):
            github.collect({**self.hub_customer(), "me": {}}, "", NOW)
        self.assertEqual(fake.seen, [])

    def test_github_errors_say_what_to_do_and_quote_nothing(self):
        fake = FakeHub(self, {"webshop": [gh_pull()]}, login="ME")
        self.assertTrue(self.read_hub(), "the login is compared without case")

        def says(**more):
            with self.assertRaises(http.SourceError) as caught:
                self.read_hub(**more)
            shown = "".join(traceback.format_exception(type(caught.exception), caught.exception,
                                                       caught.exception.__traceback__))
            self.assertNotIn(TOKEN, shown)
            return str(caught.exception)
        fake.login = "anna"
        self.assertEqual(says(), "GitHub did not accept the token as the login of me.github in customer.json")
        fake.login = "me"
        fake.errors["viewer"] = 401, {"message": "Bad credentials " + TOKEN}
        self.assertEqual(says(), "GitHub refused the token, or it has expired (401): make a new one and store it as "
                                 "agent-office-acme-github")
        limited = "GitHub is limiting requests"
        for status, answer in ((403, {"message": TOKEN}), (429, {}),
                               (200, {"errors": [{"type": "RATE_LIMITED", "message": TOKEN}]}),
                               (200, {"errors": [{"type": "RATE_LIMIT"}]}),
                               (200, {"errors": [{"message": "You have exceeded a secondary rate limit. " + TOKEN}]})):
            fake.errors["viewer"] = status, answer
            self.assertEqual(says(), limited, answer)
        fake.errors = {"viewer": (200, {"data": {"viewer": {"login": "me"}}, "errors": [{"message": TOKEN}]})}
        self.assertEqual(says(), "GitHub gave an error")
        cannot = ("GitHub cannot read acme/%s: check that the token is for this repository, that it may read pull requests "
                  "and issues, and that the organisation has approved it")
        fake.errors = {}
        self.assertEqual(says(repos=["webshop", "secret"]), cannot % "secret")
        # what the token may not read, with data beside it
        denied = {"type": "FORBIDDEN", "path": ["repository", "issues"], "message": TOKEN}
        fake.errors["issues"] = 200, {"data": {"repository": None}, "errors": [denied]}
        self.assertEqual(says(), cannot % "webshop")
        # without an error, and nothing there
        fake.errors["issues"] = 200, {"data": {"repository": None}}
        self.assertEqual(says(), cannot % "webshop")
        # "not found" is only forgiven for the one thing that is read by its number
        for name in ("pulls", "one"):
            fake.errors = {name: (200, {"data": {"repository": {}}, "errors": [
                {"type": "NOT_FOUND", "path": ["repository", "somethingElse"], "message": TOKEN}]})}
            self.assertEqual(says(), cannot % "webshop")
        fake.errors = {"one": (200, {"data": {"repository": {}}, "errors": [{"type": "SERVICE_UNAVAILABLE"}]})}
        self.assertEqual(says(), "GitHub gave an error while it read acme/webshop")
        fake.errors = {"one": (200, b"<html>" + TOKEN.encode())}
        self.assertEqual(says(), "GitHub sent an answer that cannot be read, or the request could not be made")

    def test_github_follows_every_page_at_every_level(self):
        comments = lambda: [gh_comment(body="one?"), gh_comment("ben", body="two?")]
        pull = gh_pull(requests=[gh_request("anna"), gh_request("ben")], comments=comments(),
                       reviews=[gh_review(body="three?"), gh_review("APPROVED", "ben", body="four?")],
                       threads=[gh_thread(*comments()), gh_thread(*comments())])
        asked = gh_pull(8, "anna", requests=[gh_request("ben"), gh_request()], events=[gh_asked(NOW - 50), gh_asked(NOW - 40)])
        tickets = [gh_issue(3, assignees=("ben", "me"), comments=comments()), gh_issue(4, comments=comments())]
        fake = FakeHub(self, {"webshop": [pull, asked] + tickets}, size=1)
        records = self.read_hub()
        self.assertEqual(sum(r["kind"] == "message" for r in records.values()), 4 + 4 + 4)
        self.assertEqual(len(records["acme/webshop#7"]["data"]["open_discussions"]), 3)
        self.assertEqual((records["acme/webshop#8"]["data"]["reviewer_me"], records["acme/webshop#8"]["data"]["review_asked_at"]),
                         (True, NOW - 40))
        self.assertEqual([records["acme/webshop#%d" % n]["data"]["assignee"] for n in (3, 4)], ["me", "me"])
        self.assertEqual({n for n, _ in fake.asked() if "." in n},
                         {"PullRequest.reviewRequests", "PullRequest.reviews", "PullRequest.comments",
                          "PullRequest.reviewThreads", "PullRequest.timelineItems", "PullRequestReviewThread.comments",
                          "Issue.assignees", "Issue.comments"})
        self.assertEqual({n for n in github.QUERIES if "." in n}, {n for n, _ in fake.asked() if "." in n})
        for cursor in ("1", None):          # the same again, or no word where to go on
            page = {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": cursor}}
            fake.errors["PullRequest.comments"] = 200, {"data": {"node": {"comments": page}}}
            with self.assertRaisesRegex(http.SourceError, "^GitHub gave the same page of a list twice$"):
                self.read_hub()

    def test_github_a_reviewer_that_the_token_may_not_see_is_no_failure(self):
        hidden = lambda: gh_request(kind="Hidden")
        mine = gh_pull(requests=[gh_request("ben"), hidden()])
        other = gh_pull(8, "anna", requests=[hidden(), hidden()])
        asked = gh_pull(9, "anna", requests=[hidden(), gh_request()], events=[
            {"__typename": "ReviewRequestedEvent", "createdAt": gh_time(NOW - 90), **hidden()}, gh_asked(NOW - 50)])
        fake = FakeHub(self, {"webshop": [mine, other, asked]}, size=1)     # the list, the next pages, the single query
        records = self.read_hub()
        self.assertEqual(sorted(records), ["acme/webshop#7", "acme/webshop#9"])
        self.assertTrue(records["acme/webshop#7"]["data"]["has_reviewer"])
        self.assertEqual((records["acme/webshop#9"]["data"]["reviewer_me"], records["acme/webshop#9"]["data"]["review_asked_at"]),
                         (True, NOW - 50))
        self.assertTrue({"pulls", "one", "PullRequest.reviewRequests", "PullRequest.timelineItems"}
                        <= {n for n, _ in fake.asked()})
        # only that: refused, on that field, with nothing there
        here = {"pullRequests": {"nodes": [{"id": "P", "number": 1, "author": None, "reviewRequests": {
            "nodes": [{"requestedReviewer": None}, {"requestedReviewer": {"__typename": "User", "login": "ben"}}],
            "pageInfo": {"hasNextPage": False, "endCursor": "1"}}}], "pageInfo": {"hasNextPage": False, "endCursor": "1"}}}
        at = ["repository", "pullRequests", "nodes", 0, "reviewRequests", "nodes"]
        good = {"type": "FORBIDDEN", "path": at + [0, "requestedReviewer"], "message": TOKEN}
        for other_error in ({"type": "FORBIDDEN", "path": ["repository", "issues"]}, {"type": "SERVICE_UNAVAILABLE"},
                            {**good, "type": "NOT_FOUND"}, {**good, "path": at + [1, "requestedReviewer"]},
                            {**good, "path": at + [5, "requestedReviewer"]}, {**good, "path": at + [0]},
                            {"type": "FORBIDDEN"}):
            for errors in ([other_error], [good, other_error]):
                fake.errors["pulls"] = 200, {"data": {"repository": here}, "errors": errors}
                with self.assertRaisesRegex(http.SourceError, "^GitHub (cannot read|gave an error)", msg=errors):
                    self.read_hub()

    def test_github_an_answer_with_a_hole_in_it_fails(self):
        cannot = "^GitHub sent an answer that cannot be read$"
        for where, pull in (("comments", gh_pull(comments=[None])), ("threads", gh_pull(threads=[None])),
                            ("thread comments", gh_pull(threads=[gh_thread(None)])),
                            ("issue comments", gh_issue(comments=[None]))):
            FakeHub(self, {"webshop": [pull]})
            with self.assertRaisesRegex(http.SourceError, cannot, msg=where):
                self.read_hub()
        page = {"nodes": [None], "pageInfo": {"hasNextPage": False, "endCursor": "1"}}
        for name, field in (("pulls", "pullRequests"), ("issues", "issues")):
            fake = FakeHub(self)
            fake.errors[name] = 200, {"data": {"repository": {field: page}}}
            with self.assertRaisesRegex(http.SourceError, cannot, msg=name):
                self.read_hub()
        # a request with nothing in it is still a request, to somebody else
        FakeHub(self, {"webshop": [gh_pull(requests=[None])]})
        self.assertTrue(self.read_hub()["acme/webshop#7"]["data"]["has_reviewer"])
        # nothing under a number, and not a word why: that is not "deleted"
        fake = FakeHub(self)
        fake.errors["one"] = 200, {"data": {"repository": {"nameWithOwner": "acme/webshop", "issueOrPullRequest": None}}}
        with self.assertRaisesRegex(http.SourceError, cannot):
            self.read_hub(known=["acme/webshop#7"])

    def test_github_review_asked_of_me(self):
        s = self.open()
        pull = gh_pull(author="anna", draft=True, requests=[gh_request()], events=[gh_asked(NOW - 900)])
        fake = FakeHub(self, {"webshop": [pull]})
        asked = [("waiting_on_you", "", "review asked")]
        self.assertEqual(self.run_hub(s, fake), [], "a draft does not ask")
        pull["isDraft"] = False
        pull["timelineItems"] = [gh_asked(NOW - 900), gh_ready(NOW - 800)]
        self.assertEqual(self.run_hub(s, fake), asked)
        self.assertEqual(s.record("github", "acme/webshop#7")["data"]["review_asked_at"], NOW - 800)
        first, = self.live(s)
        self.assertEqual(self.run_hub(s, fake), asked)
        self.assertEqual(self.live(s), [first], "the same again changes nothing")
        # a comment of mine answers a question in the conversation, not the request: GitHub still asks my review
        said = lambda key, ts, **more: rec("acme/webshop#7/comment/" + key, "acme/webshop#7", ts, source="github",
                                           data={"discussion": "conversation"}, **more)
        question = said("q", NOW - 790)
        s.put(question)
        item = s.add_item("waiting_on_you", "Anna asks", question["thread"], [question])
        s.put(said("a", NOW - 750, mine=True))
        self.assertEqual(rules.own_replies(s, NOW), [item])
        for _ in range(2):
            self.assertEqual((self.run_hub(s, fake), rules.own_replies(s, NOW)), (asked, []))
        # any review takes me out of the requests, and that answers it
        pull["reviewRequests"], pull["reviews"] = [], [gh_review("COMMENTED", "me", NOW - 700)]
        self.assertEqual(self.run_hub(s, fake), [])
        pull["reviewRequests"] = [gh_request()]
        pull["timelineItems"] += [gh_asked(NOW - 600)]
        self.assertEqual(self.run_hub(s, fake), asked, "asked again")
        s.act(next(i["id"] for i in self.live(s) if i["state"] != "closed"), "done")
        self.assertEqual(self.run_hub(s, fake), [], "what I marked done stays away")
        pull["timelineItems"] += [gh_asked(NOW - 500, "ben"), gh_ready(NOW - 400)]
        self.assertEqual(self.run_hub(s, fake), asked, "published again")
        # a request to a team that I am in is not one to me, and neither is one to somebody else
        fake.repos["webshop"] = [gh_pull(9, "anna", requests=[gh_request(kind="Team"), gh_request("ben"), gh_request(kind=None)])]
        self.assertEqual(self.run_hub(self.open("team"), fake), [])
        self.assertEqual([n for n, _ in fake.asked()][-2:], ["issues", "issues"], "it was not even read")

    def test_github_on_my_pull_request(self):
        def mine(skip=(), **more):
            FakeHub(self, {"webshop": [gh_pull(**more)]})
            return self.run_hub(self.open("c%d" % len(list(self.base.iterdir()))), None, skip_users=list(skip))
        comments = [("waiting_on_you", "", "answer the open comments")]
        changes = [("waiting_on_you", "", "a reviewer waits for your changes")]
        waits = [("waiting_on_them", "", "waiting for the review")]
        approved = [("to_do", "in_progress", "approved, not merged yet")]
        nobody = [("to_do", "in_progress", "no reviewer yet")]
        anna, my = lambda: gh_comment("anna"), lambda: gh_comment("me", body="done")
        self.assertEqual(mine(), nobody)
        self.assertEqual(mine(threads=[gh_thread(my(), anna())]), comments)
        self.assertEqual(mine(threads=[gh_thread(anna(), my())]), nobody)
        self.assertEqual(mine(threads=[gh_thread(anna(), resolved=True)]), nobody)
        self.assertEqual(mine(threads=[gh_thread(gh_comment("linter", kind="Bot"))]), comments)
        self.assertEqual(mine(threads=[gh_thread(anna(), gh_comment("me", state="PENDING"))]), comments,
                         "a draft of my answer is no answer")
        self.assertEqual(mine(threads=[gh_thread(my(), gh_comment("build", body="ok"))], skip=["Build"]), nobody)
        self.assertEqual(mine(requests=[gh_request("anna")]), waits)
        self.assertEqual(mine(requests=[gh_request(kind="Team")]), waits)
        self.assertEqual(mine(requests=[gh_request(kind=None)]), waits, "a team that the token cannot see")
        self.assertEqual(mine(reviews=[gh_review("COMMENTED")]), waits)
        self.assertEqual(mine(reviews=[gh_review("COMMENTED", "me")]), nobody, "my answers in threads are reviews too")
        self.assertEqual(mine(reviews=[gh_review("COMMENTED", "linter", kind="Bot")]), nobody)
        self.assertEqual(mine(reviews=[gh_review("APPROVED")]), approved)
        self.assertEqual(mine(reviews=[gh_review("APPROVED")], requests=[gh_request("ben")]), waits)
        self.assertEqual(mine(reviews=[gh_review("CHANGES_REQUESTED")]), changes)
        self.assertEqual(mine(reviews=[gh_review("CHANGES_REQUESTED", None), gh_review("APPROVED", "ben")]), changes)
        self.assertEqual(mine(reviews=[gh_review("CHANGES_REQUESTED", ts=NOW - 90), gh_review("COMMENTED", ts=NOW - 60)]),
                         changes, "a comment does not take the request back")
        self.assertEqual(mine(reviews=[gh_review("APPROVED", ts=NOW - 60), gh_review("CHANGES_REQUESTED", ts=NOW - 90)]),
                         approved, "the latest one counts, in whatever order they come")
        self.assertEqual(mine(reviews=[gh_review("CHANGES_REQUESTED")], requests=[gh_request("anna")]), waits,
                         "asked again")
        self.assertEqual(mine(reviews=[gh_review("DISMISSED")]), nobody)
        self.assertEqual(mine(draft=True), nobody)

    def test_github_conversation_bots_and_mentions(self):
        talk = [gh_comment("anna", NOW - 400, "@Me: which date? and @me-too, @me.too, x@me.example"),
                gh_comment("linter", NOW - 390, "score 7", "Bot"), gh_comment(None, NOW - 380, "@me gone"),
                gh_comment("build", NOW - 370, "built"), gh_comment("me", NOW - 360, "tomorrow"),
                gh_comment("ben", NOW - 30 * DAY, "long ago"),
                gh_comment("ben", NOW - 30 * DAY, "edited", updatedAt=gh_time(NOW - 100))]
        reviews = [gh_review("COMMENTED", "anna", NOW - 300, "body of a review"), gh_review("APPROVED", "ben", NOW - 200),
                   gh_review("COMMENTED", "linter", NOW - 200, "a report", "Bot"),
                   gh_review("PENDING", "me", NOW - 100, "not sent")]
        notes = [gh_thread(gh_comment("linter", NOW - 250, "@me unused", "Bot"), gh_comment("me", NOW - 240, "kept")),
                 gh_thread(gh_comment("anna", NOW - 230, "old"), gh_comment("me", NOW - 220, "fixed"), resolved=True)]
        pull = gh_pull(comments=talk, reviews=reviews, threads=notes, title="Ask @me about @ben")
        fake = FakeHub(self, {"webshop": [pull]})
        records = self.read_hub(skip_users=["Build"])
        record = records.pop("acme/webshop#7")
        self.assertEqual((record["text"], record["ts"], record["link"]),
                         ("Ask @you about @ben", NOW - 230, "https://github.com/acme/webshop/pull/7"))
        shown = sorted((r["ts"] - NOW, r["kind"], r["author"], r["data"]["discussion"].split("_")[0], r["text"])
                       for r in records.values())
        self.assertEqual(shown[1:], [
            (-400, "message", "anna", "conversation", "@you: which date? and @me-too, @me.too, x@me.example"),
            (-380, "message", "", "conversation", "@you gone"),
            (-360, "message", "me", "conversation", "tomorrow"),
            (-300, "message", "anna", "conversation", "body of a review"),
            (-250, "message", "linter", "T", "@you unused"),
            (-240, "message", "me", "T", "kept"),
            (-220, "reply", "me", "T", "fixed")])
        self.assertEqual(shown[0][4], "edited")
        self.assertEqual(record["data"]["open_discussions"], sorted(["conversation", notes[0]["id"]]))
        # the position: only what is new or edited since then, with an hour of overlap; the rest stays as it is
        at = lambda time: json.dumps({"acme/webshop": ["acme/webshop", time]})
        later = self.read_hub(position=at(NOW + 3600 - 330), now=NOW + 7200, skip_users=["Build"])
        self.assertEqual(sorted(r["text"] for r in later.values() if r["data"].get("discussion") == "conversation"),
                         ["body of a review", "edited"])
        self.assertEqual(later["acme/webshop#7"]["data"], record["data"])
        self.assertEqual(later["acme/webshop#7"]["ts"], record["ts"])
        # without a time that can be read, and with a clock that was wrong: as in a first run
        for position in ("", str(NOW), "[]", "{", json.dumps({"acme/webshop": NOW}), at(None), at("soon"), at(NOW + 9 * DAY)):
            read = self.read_hub(position=position, now=NOW + 7200, skip_users=["Build"])
            self.assertEqual(set(read), {*records, "acme/webshop#7"}, position)

    def test_github_conversation_is_answered_in_the_conversation_only(self):
        s = self.open()
        question = gh_comment("anna", NOW - 400, "which date?")
        pull = gh_pull(comments=[question])
        FakeHub(self, {"webshop": [pull]})

        def read():
            records = list(self.read_hub().values())
            rules.merge_requests(s, [r for r in records if r["kind"] == "mr"], NOW)
            for r in records:
                if r["kind"] != "mr":
                    s.put(r)
            return rules.own_replies(s, NOW)
        read()
        asked = [r for r in s.records() if r["text"] == "which date?"]
        item = s.add_item("waiting_on_you", "Anna asks", asked[0]["thread"], asked)
        pull["reviewThreads"] = [gh_thread(gh_comment("anna", NOW - 300), gh_comment("me", NOW - 200), resolved=True)]
        self.assertEqual(read(), [], "a reply in a review thread")
        pull["reviews"] = [gh_review("COMMENTED", "me", NOW - 100, "on Friday")]
        self.assertEqual(read(), [item])

    def test_github_issues(self):
        s = self.open()
        mine = gh_issue(3, comments=[gh_comment("anna", body="@me when?"), gh_comment("linter", kind="Bot")])
        made = gh_issue(4, "me", assignees=())
        named = gh_issue(5, assignees=("ben",), mentions=True)
        old = gh_issue(6, assignees=(), mentions=True, updated=NOW - 20 * DAY)
        other = gh_issue(8, assignees=("ben",))
        closed = gh_issue(9, state="CLOSED")
        fake = FakeHub(self, {"webshop": [mine, made, named, old, other, closed, gh_pull(10, "anna")]})
        records = self.read_hub()
        self.assertEqual(sorted(r["key"] for r in records.values() if r["kind"] == "ticket"),
                         ["acme/webshop#3", "acme/webshop#4", "acme/webshop#5"])
        ticket = records["acme/webshop#3"]
        self.assertEqual((ticket["data"], ticket["link"], ticket["author"], ticket["mine"]),
                         ({"status": "open", "category": "new", "priority": "", "in_sprint": False, "assignee": "me",
                           "creator": "anna", "created": NOW - 5 * DAY}, "https://github.com/acme/webshop/issues/3", "anna", False))
        self.assertEqual([(r["text"], r["thread"]) for r in records.values() if r["kind"] == "message"],
                         [("@you when?", "acme/webshop#3")])
        todo = [("to_do", "assigned", "Search is slow"), ("to_do", "created", "Search is slow")]
        self.assertEqual(sorted(self.run_hub(s, fake)), todo)
        self.assertEqual(sorted(i["thread"] for i in self.live(s) if i["part"] == "to_do"), ["acme/webshop#3", "acme/webshop#4"])
        # unassigned: it left the queries, and is read by its number
        mine["assignees"] = []
        self.assertEqual(self.run_hub(s, fake), todo[1:])
        self.assertIn(("one", {"owner": "acme", "name": "webshop", "number": 3}), fake.asked())
        mine["assignees"] = [{"login": "Me"}]
        self.assertEqual(sorted(self.run_hub(s, fake)), todo, "assigned again, whatever the case of the login")
        mine["issueState"] = "CLOSED"
        self.assertEqual(self.run_hub(s, fake), todo[1:])
        mine["issueState"] = "OPEN"
        self.assertEqual(sorted(self.run_hub(s, fake)), todo)

    def test_github_finished_moved_and_deleted(self):
        for state, known in (("MERGED", "merged"), ("CLOSED", "closed")):
            s = self.open(known)
            fake = FakeHub(self, {"webshop": [gh_pull()]})
            self.assertEqual(len(self.run_hub(s, fake)), 1)
            fake.repos["webshop"] = [gh_pull(state=state, comments=[gh_comment()])]
            self.assertEqual(self.run_hub(s, fake), [])
            self.assertEqual(s.record("github", "acme/webshop#7")["data"]["state"], known)
            self.assertEqual(len(s.records()), 1, "no comments of a finished one")
        # deleted or moved away: closed under its old key, whether it was a pull request or an issue
        s = self.open("gone")
        fake = FakeHub(self, {"webshop": [gh_pull(), gh_issue()], "api": [gh_issue(11)]})
        self.assertEqual(len(self.run_hub(s, fake, repos=["webshop", "api"])), 3)
        moved = fake.repos["webshop"]
        back = [i["id"] for i in self.live(s) if i["thread"] in ("acme/webshop#3", "acme/webshop#7") and i["part"] == "to_do"]
        fake.repos["webshop"] = []
        self.assertEqual(len(self.run_hub(s, fake, repos=["webshop", "api"])), 1)
        self.assertEqual({i["thread"] for i in self.live(s) if i["state"] != "closed" and i["part"] != "news"}, {"acme/api#11"})
        self.assertEqual(s.record("github", "acme/webshop#7")["data"]["state"], "closed")
        self.assertEqual(s.record("github", "acme/webshop#3")["data"]["category"], "done")
        self.assertEqual(len(self.run_hub(s, fake, repos=["webshop", "api"])), 1)
        # what I bring back stays, as with anything else that is finished
        for item in back:
            s.act(item, "reopen")
        self.assertEqual((len(back), len(self.run_hub(s, fake, repos=["webshop", "api"]))), (2, 3))
        for item in back:
            s.act(item, "done")
        # and back again
        fake.repos["webshop"] = moved
        self.assertEqual(len(self.run_hub(s, fake, repos=["webshop", "api"])), 3)
        # GitHub can answer with what it moved to
        fake.errors["one"] = 200, {"data": {"repository": {"nameWithOwner": "acme/webshop", "issueOrPullRequest": {
            "__typename": "Issue", "number": 3, "repository": {"nameWithOwner": "acme/other"}}}}}
        fake.repos["webshop"] = []
        for number in (3, 99):          # another repository, or another number
            records = github.collect(self.hub_customer(), "", NOW, ("acme/webshop#%d" % number,))[0]
            self.assertEqual([r["kind"] for r in records], ["gone"])
        # a repository that the settings do not name, or write otherwise, is not followed: nothing stays behind
        fake = FakeHub(self)
        records = github.collect(self.hub_customer(), "", NOW, (
            "SHOP-1", "acme/webshop!7", "web PR 7", "41", "acme/gone#1", "globex/webshop#1", "acme/Webshop#2", "Acme/webshop#3"))[0]
        self.assertEqual([(r["key"], r["kind"]) for r in records], [
            (k, "gone") for k in ("acme/gone#1", "globex/webshop#1", "acme/Webshop#2", "Acme/webshop#3")])
        self.assertEqual([n for n, _ in fake.asked() if n == "one"], [], "and it is not asked about")
        for cid, repo in (("renamed", "shop"), ("removed", "api"), ("capital", "Webshop")):
            s = self.open(cid)
            FakeHub(self, {"webshop": [gh_pull()]})
            self.assertEqual(len(self.run_hub(s, None)), 1)
            FakeHub(self, {repo: [gh_pull()]})
            self.assertEqual(len(self.run_hub(s, None, repos=[repo])), 1, "nothing left behind, nothing double")
            self.assertEqual({i["thread"] for i in self.live(s) if i["state"] != "closed"}, {"acme/%s#7" % repo})

    def test_github_builds_links_itself_when_githubs_are_not_its_own(self):
        pull = gh_pull(comments=[gh_comment(url="https://example.test/x")], threads=[gh_thread(gh_comment(url=None))])
        pull["url"] = "javascript:alert(1)"
        ticket = gh_issue()
        ticket["url"] = "http://github.com/acme/webshop/issues/3"
        FakeHub(self, {"webshop": [pull, ticket]})
        records = self.read_hub()
        self.assertEqual({r["link"] for r in records.values()},
                         {"https://github.com/acme/webshop/pull/7", "https://github.com/acme/webshop/issues/3"})

    def test_http_refuses_another_host_and_redirects(self):
        other = Fake(self, lambda path, query: (200, {}, {}))
        for target in (other.url + "/steal", "/elsewhere"):
            fake = Fake(self, lambda path, query: (302, {}, {"Location": target}))
            with self.assertRaises(http.SourceError):
                http.get_json(fake.url, "/start", {}, {"PRIVATE-TOKEN": TOKEN})
            self.assertEqual(fake.paths(), ["/start"])
        for base, path in ((other.url, "@example.test/x"), ("http://example.test", "/x"), ("file:///etc", "/x")):
            with self.assertRaises(http.SourceError, msg=base + path):
                http.get_json(base, path, {}, {"PRIVATE-TOKEN": TOKEN})
        self.assertEqual(other.seen, [])

    def test_error_text_has_no_token(self):
        fake = Fake(self, lambda path, query: (401, {"message": "bad token " + TOKEN}, {}))
        for source, customer, name in ((jira, self.jira_customer(fake), "Jira"),
                                       (gitlab, self.gitlab_customer(fake), "GitLab"),
                                       (azure, self.azure_customer(fake), "Azure DevOps")):
            with self.assertRaises(http.SourceError) as caught:
                source.collect(customer, "", NOW)
            said = " is not signed in: run az login in a terminal" if source is azure else " refused the login (401)"
            self.assertEqual(str(caught.exception), name + said)
            self.assertNotIn(TOKEN, "".join(traceback.format_exception(type(caught.exception), caught.exception,
                                                                       caught.exception.__traceback__)))
        for bad in (TOKEN + "\n", TOKEN + "\u20ac"):      # http.client would quote the value in its own error
            try:
                http.get_json(fake.url, "/x", {}, {"PRIVATE-TOKEN": bad})
            except http.SourceError:
                self.assertNotIn(TOKEN, traceback.format_exc())
            else:
                self.fail("no error")

    def test_a_login_that_is_not_mine_fails_the_source(self):
        for source, make, path, answers in (
                (jira, self.jira_customer, "/rest/api/3/myself", ((200, {"accountId": "anna-1"}), (200, {}), (401, {}))),
                (gitlab, self.gitlab_customer, "/api/v4/user", ((200, {"id": 2}), (200, {}), (401, {}))),
                (azure, self.azure_customer, "/_apis/connectionData",
                 ((200, {"authenticatedUser": {"id": ANNA}}), (200, {}), (401, {})))):
            # what an anonymous visitor gets: no error, and nothing there
            fake = Fake(self, lambda path, query: (200, {"issues": [], "isLast": True} if "jql" in query else [],
                                                   {"X-Next-Page": ""}))
            for status, data in answers:
                fake.who[path] = (status, data, {})
                del fake.seen[:]
                with self.assertRaisesRegex(http.SourceError, "login|token|signed in|az login"):
                    source.collect(make(fake), "", NOW)
                self.assertEqual(fake.paths(), [path])

    def run_rules(self, s, records, seen_before=True):
        """What a run does with the records, apart from the PM."""
        for r in records:
            if r["kind"] in ("message", "reply"):
                s.put(r)
        rules.tickets(s, [r for r in records if r["kind"] == "ticket"], seen_before, NOW, "me-1")
        rules.merge_requests(s, [r for r in records if r["kind"] == "mr"], NOW)
        rules.own_replies(s, NOW)

    def live(self, s):
        return s.items(math.inf)

    def known(self, s):
        return tuple(i["thread"] for i in self.live(s))

    def test_moved_ticket_and_merge_request_close_their_items(self):
        s = self.open()
        fake = self.jira_fake(mine=[issue("SHOP-1")])
        self.run_rules(s, jira.collect(self.jira_customer(fake), "", NOW)[0], seen_before=False)
        self.assertEqual([(i["part"], i["thread"]) for i in self.live(s)], [("to_do", "SHOP-1")])
        fake = self.jira_fake(mine=[issue("WEB-5")], single={"SHOP-1": issue("WEB-5")})
        records = jira.collect(self.jira_customer(fake), str(NOW), NOW, self.known(s))[0]
        old = {r["key"]: r for r in records}["SHOP-1"]
        self.assertEqual((old["data"]["assignee"], old["data"]["creator"], old["data"]["status"], old["mine"]),
                         ("", "", "To Do", False))
        self.run_rules(s, records)
        self.assertEqual({i["thread"] for i in self.live(s) }, {"WEB-5"})

        s = self.open("globex")
        fake = self.gitlab_fake(author=[merge(7)])
        self.run_rules(s, gitlab.collect(self.gitlab_customer(fake), "", NOW)[0])
        self.assertEqual([i["thread"] for i in self.live(s)], ["acme/web/shop!7"])
        renamed = dict(merge(7), references={"full": "acme/web/store!7"})
        fake = self.gitlab_fake(author=[renamed], single={7: "moved"})
        self.run_rules(s, gitlab.collect(self.gitlab_customer(fake), "", NOW, self.known(s))[0])
        self.assertEqual({i["thread"] for i in self.live(s) }, {"acme/web/store!7"})
        self.assertNotIn("/api/v4/projects/2/merge_requests/7", fake.paths())          # not followed
        fake = Fake(self, lambda path, query: (301, {}, {"Location": "/elsewhere"}))
        with self.assertRaisesRegex(http.SourceError, "redirect"):                     # on any other call
            gitlab.collect(self.gitlab_customer(fake), "", NOW)

    def test_reply_and_resolve_closes_the_item(self):
        # asked to review: I comment and the author resolves it before the next run
        s, discussions = self.open(), []
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
        self.run_rules(s, gitlab.collect(self.gitlab_customer(fake), "", NOW)[0])
        self.assertEqual([i["part"] for i in self.live(s)], ["waiting_on_you"])
        discussions.append({"notes": [note(1, author=1, ts=NOW - 60, resolved=True)]})
        self.run_rules(s, gitlab.collect(self.gitlab_customer(fake), "", NOW, self.known(s))[0])
        self.assertEqual(self.live(s), [])

        # a question on my merge request: the rules and the PM each made an item
        s, discussions = self.open("globex"), [{"notes": [note(1)]}]
        fake = self.gitlab_fake(author=[merge()], discussions=discussions)
        records = gitlab.collect(self.gitlab_customer(fake), "", NOW)[0]
        self.run_rules(s, records)
        s.add_item("waiting_on_you", "Anna asks to rename", records[1]["thread"], [records[1]], by="pm")
        s.mark_judged(records[1:])
        self.assertEqual([i["part"] for i in self.live(s)], ["waiting_on_you", "waiting_on_you"])
        discussions[0]["notes"] = [note(1, resolved=True), note(2, author=1, ts=NOW - 60, resolved=True)]
        self.run_rules(s, gitlab.collect(self.gitlab_customer(fake), "", NOW, self.known(s))[0])
        self.assertEqual([i["part"] for i in self.live(s)], ["waiting_on_them"])

    def run_gitlab(self, s, fake):
        """One run in which the PM reads the notes and lists nothing. Returns the records by the number of the
        note, the merge request as 0."""
        records = gitlab.collect(self.gitlab_customer(fake), "", NOW, self.known(s))[0]
        self.run_rules(s, records)
        s.start_check()
        s.mark_read([r for r in records if r["kind"] == "message"])
        return {int(r["key"].partition("/note/")[2] or 0): r for r in records}

    def ask_item(self, s, *records):
        """What the PM does with questions: one item about these notes."""
        item = s.add_item("waiting_on_you", "Anna asks", records[0]["thread"], list(records))
        s.mark_judged(list(records))
        return item

    def test_my_note_answers_only_its_own_discussion(self):
        for own in (False, True):       # on Anna's merge request and on mine
            s = self.open("own" if own else "acme")
            a, b, c = [note(1)], [note(2)], [note(3, resolved=True)]
            discussions = [{"notes": n} for n in (a, b, c)]
            merges = {"author": [merge()]} if own else {"reviewer": [merge(author=2, reviewers=(1,))]}
            fake = self.gitlab_fake(discussions=discussions, **merges)
            records = self.run_gitlab(s, fake)
            self.assertEqual([records[n]["data"] for n in (1, 2)], [{"discussion": "d0"}, {"discussion": "d1"}])
            in_a, in_both = self.ask_item(s, records[1]), self.ask_item(s, records[2])
            s.update_item(in_both, "pm", records=[records[1]])
            review, = [i["id"] for i in self.live(s) if i["made_by"] == "rule"]

            def still_open():
                return {i["id"] for i in self.live(s) if i["state"] == "open"} & {in_a, in_both, review}

            # in a resolved discussion, and as a plain comment
            c.append(note(4, author=1, ts=NOW - 900, resolved=True))
            discussions.append({"notes": [note(5, author=1, ts=NOW - 800, resolvable=False)]})
            self.run_gitlab(s, fake)
            self.assertEqual(still_open(), {in_a, in_both, review} if own else {in_a, in_both})
            a.append(note(6, author=1, ts=NOW - 700))
            self.run_gitlab(s, fake)
            self.assertEqual(still_open(), {in_both, review} if own else {in_both})
            b.append(note(7, author=1, ts=NOW - 600))
            self.run_gitlab(s, fake)
            self.assertEqual(still_open(), set())

    def test_my_resolved_notes_are_not_judged(self):
        s = self.open()
        mine, plain = note(1, author=1, body="can you rename this field?"), note(3, author=1, resolvable=False)
        old = [note(4, author=1, resolved=True), note(5, resolved=True)]
        discussions = [{"notes": n} for n in ([mine], [plain], old)]
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
        records = self.run_gitlab(s, fake)
        self.assertEqual({n: r["kind"] for n, r in records.items()}, {0: "mr", 1: "message", 3: "message", 4: "reply"})
        self.assertEqual({r["key"] for r in s.unjudged()}, {records[1]["key"], records[3]["key"]})
        # not judged yet when the discussion is resolved, and judged when it is
        for judged in (False, True):
            if judged:
                s.mark_judged([records[1], records[3]])
                item = s.add_item("waiting_on_them", "Anna renames it", records[1]["thread"], [records[1]])
                s.act(item, "done")
            before = self.live(s)
            discussions[0]["notes"] = [dict(mine, resolved=True), note(2, resolved=True, body="done")]
            self.assertEqual(self.run_gitlab(s, fake)[1]["kind"], "reply")
            self.assertNotIn(records[1]["key"], [r["key"] for r in s.unjudged()])
            self.assertEqual(self.live(s), before)
            discussions[0]["notes"] = [mine]
            self.run_gitlab(s, fake)
            self.assertEqual(records[1]["key"] in [r["key"] for r in s.unjudged()], not judged)
            self.assertEqual(self.live(s), before)

    def test_review_request_after_my_older_comment_is_shown(self):
        def system(nid, body, author=2):
            return {"notes": [note(nid, author, NOW - 600 + nid, system=True, resolvable=False, body=body)]}

        me = "requested review from @me"
        for body, author, shown in ((me, 2, True), ("requested review from @bob, @me, and @eve", 2, True),
                                    (me + " and removed review request for @bob", 2, True), (me, 1, False),
                                    ("requested review from @me-too and @me.too", 2, False),
                                    ("requested review from @bob and removed review request for @me", 2, False)):
            s = self.open("c%d" % len(list(self.base.iterdir())))
            fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=[
                {"notes": [note(1, author=1, ts=NOW - DAY, resolvable=False, body="add me when it is ready")]},
                system(2, body, author), system(3, "added 1 commit")])
            for _ in range(2):
                self.assertEqual(self.run_gitlab(s, fake)[0]["ts"], NOW - 598 if shown else NOW - 5 * DAY, body)
                self.assertEqual([i["part"] for i in self.live(s) if i["state"] == "open"],
                                 ["waiting_on_you"] if shown else [], body)

    def whole_run(self, fake, cid="acme", ask=None):
        """A real run with the real GitLab source. Without `ask` the PM finds nothing in any message."""
        self.customer(cid, me={"gitlab": 1}, sources={"gitlab": {"url": fake.url}})

        def nothing(customer, payload, budget):
            return {"records": [{"record": m["record"], "part": "nothing"} for m in payload["new"]]}, 0.01
        result = run.run(cid, self.base, NOW, {"gitlab": gitlab.collect}, ask or nothing)
        self.assertEqual((result["error"], result["failed"], result["judge_error"], result["left"]), ("", [], "", 0))
        s = store.Store(config.load(cid, self.base))
        self.addCleanup(s.close)
        return s, [i for i in s.items(math.inf) if i["state"] != "closed"]

    def test_review_asked_again_is_shown_again(self):
        def asked(nid, ts, author=2, body="requested review from @me"):
            return {"notes": [note(nid, author, ts, system=True, resolvable=False, body=body)]}

        for n, (first, how) in enumerate([(first, how) for first in (True, False)
                                          for how in ("comment", "done", "not_mine", "snooze", "open")]):
            with self.subTest(how, first_request_has_a_note=first):
                cid = "c%d" % n
                discussions = [asked(1, NOW - 900)] if first else []
                fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
                s, (item,) = self.whole_run(fake, cid)
                if how == "comment":
                    discussions.append({"notes": [note(2, author=1, ts=NOW - 800, resolvable=False)]})
                elif how != "open":
                    s.act(item["id"], how, NOW + 30 * DAY if how == "snooze" else None)
                state = {"snooze": ["snoozed"], "open": ["open"]}.get(how, [])
                for _ in range(2):                      # nobody asked again; my own request does not count
                    self.assertEqual([i["state"] for i in self.whole_run(fake, cid)[1]], state)
                    discussions.append(asked(3, NOW - 700, author=1))
                # withdrawn and asked again between two runs
                discussions += [asked(4, NOW - 600, body="removed review request for @me"), asked(5, NOW - 500)]
                for _ in range(2):
                    s, (again,) = self.whole_run(fake, cid)
                    self.assertEqual((again["state"], again["ts"]), ("open", NOW - 500))
                self.assertEqual(again["id"] == item["id"], how != "comment")
                s.act(again["id"], "done")
                discussions.pop()                       # an older request is not a new one
                for _ in range(2):
                    self.assertEqual(self.whole_run(fake, cid)[1], [])

    def test_failed_merge_brings_nothing_back(self):
        def ask(customer, payload, budget):
            return {"records": [{"record": m["record"], "part": "waiting_on_you", "summary": "Anna asks"} for m in payload["new"]]}, 0.01
        request = {"notes": [note(1, 2, NOW - 900, system=True, resolvable=False, body="requested review from @me")]}
        for cid, me, reviewer in (("review", "reviewer", merge(author=2, reviewers=(1,))), ("mine", "author", merge())):
            with self.subTest(cid):
                opened, single = [reviewer], {}
                fake = self.gitlab_fake(**{me: opened}, single=single, discussions=[request, {"notes": [note(2)]}])
                s, live = self.whole_run(fake, cid, ask)
                by = {i["made_by"]: i["id"] for i in live}
                self.assertEqual(set(by), {"rule", "pm"})
                s.act(by["rule"], "done")
                opened.clear()
                single[7] = {**reviewer, "state": "locked"}             # GitLab is merging it
                self.assertEqual([i["id"] for i in self.whole_run(fake, cid, ask)[1]], [by["pm"]])
                opened.append(reviewer)                                 # and that failed
                for _ in range(2):
                    self.assertEqual([i["id"] for i in self.whole_run(fake, cid, ask)[1]], [by["pm"]])
                opened.clear()
                single[7] = {**reviewer, "state": "merged"}
                self.assertEqual(self.whole_run(fake, cid, ask)[1], [])

    def test_answered_review_stays_away_when_the_author_writes_later(self):
        def said(nid, author, ts, **more):
            return {"notes": [note(nid, author, ts, resolvable=False, **more)]}

        def asked(nid, ts):
            return said(nid, 2, ts, system=True, body="requested review from @me")
        for cid, first_run in (("between", True), ("together", False)):
            discussions = [asked(1, NOW - 900)]
            fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
            if first_run:
                self.assertEqual(len(self.whole_run(fake, cid)[1]), 1)
                discussions += [said(2, 1, NOW - 800), asked(3, NOW - 700)]
            discussions += [said(4, 1, NOW - 600), said(5, 2, NOW - 500, body="thanks")]
            for _ in range(2):
                self.assertEqual(self.whole_run(fake, cid)[1], [], cid)
            discussions.append(asked(6, NOW - 400))                     # not answered yet
            for _ in range(2):
                self.assertEqual(len(self.whole_run(fake, cid)[1]), 1, cid)

    def test_answered_review_leaves_when_the_author_wrote_later(self):
        for resolvable in (True, False):        # a reviewer from the start: GitLab has no note of the request
            with self.subTest(resolvable=resolvable):
                cid, discussions = "c%d" % resolvable, [{"notes": [note(1, ts=NOW - 900, resolvable=False, body="ready")]}]
                fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
                s, (item,) = self.whole_run(fake, cid)
                s.act(item["id"], "snooze", NOW + 30 * DAY)
                discussions.append({"notes": [note(2, ts=NOW - 850, resolvable=False, body="still ready")]})
                self.assertEqual([i["state"] for i in self.whole_run(fake, cid)[1]], ["snoozed"])    # not answered
                discussions += [{"notes": [note(3, author=1, ts=NOW - 800, resolvable=resolvable)]},
                                {"notes": [note(4, ts=NOW - 700, resolvable=False, body="thanks")]}]
                for _ in range(2):
                    self.assertEqual(self.whole_run(fake, cid)[1], [])
                s.act(item["id"], "reopen")     # Undo: only what I write after it counts
                discussions.append({"notes": [note(5, author=1, ts=NOW - 600, resolvable=False)]})
                for _ in range(2):
                    self.assertEqual([i["id"] for i in self.whole_run(fake, cid)[1]], [item["id"]])
                later = time.time() + 60
                discussions += [{"notes": [note(6, author=1, ts=later, resolvable=False)]},
                                {"notes": [note(7, ts=later + 60, resolvable=False)]}]
                self.assertEqual(self.whole_run(fake, cid)[1], [])

    def test_undo_lasts_when_the_review_was_asked_again(self):
        request = {"notes": [note(1, 2, NOW - 900, system=True, resolvable=False, body="requested review from @me")]}
        discussions = [request, {"notes": [note(2, author=1, ts=NOW - 700, resolvable=False)]}]
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)
        s, live = self.whole_run(fake)
        self.assertEqual(live, [])
        item, = s.items(NOW)
        s.act(item["id"], "reopen")
        # asked again before that click, and my comment came after it
        discussions[1:1] = [{"notes": [dict(request["notes"][0], id=3, created_at=gitlab_time(NOW - 800))]}]
        for _ in range(2):
            self.assertEqual([i["id"] for i in self.whole_run(fake)[1]], [item["id"]])

    def test_question_stays_when_i_answer_in_another_discussion(self):
        a, b = [note(1, body="which date?")], [note(2, resolved=True)]
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=[{"notes": a}, {"notes": b}])
        asked = []

        def ask(customer, payload, budget):
            asked.append(payload)
            return {"records": [{"record": m["record"], "part": "nothing" if m["mine"] else "waiting_on_you",
                                 "summary": "Anna asks"} for m in payload["new"]]}, 0.01
        question, = [i for i in self.whole_run(fake, ask=ask)[1] if i["made_by"] == "pm"]
        b[:] = [note(2), note(3, author=1, ts=NOW - 600, body="Friday")]
        self.whole_run(fake, ask=ask)
        live = self.whole_run(fake, ask=ask)[1]
        self.assertIn(question["id"], [i["id"] for i in live])
        self.assertEqual([(m["text"], m["discussion"]) for p in asked for m in p["new"]],
                         [("which date?", "d0"), ("please rename this", "d1"), ("Friday", "d1")])
        self.assertEqual([m["discussion"] for m in asked[1]["earlier"] + asked[1]["later"]], ["d0"])
        a.append(note(4, author=1, ts=NOW - 500))
        self.assertNotIn(question["id"], [i["id"] for i in self.whole_run(fake, ask=ask)[1]])

    def listing(self, part="waiting_on_you"):
        """A PM that puts every message on the list."""
        def ask(customer, payload, budget):
            return {"records": [{"record": m["record"], "part": part, "summary": m["text"]} for m in payload["new"]]}, 0.01
        return ask

    def by_pm(self, items):
        return [i["summary"] for i in items if i["made_by"] == "pm"]

    def test_resolved_without_a_reply_leaves_waiting_on_you(self):
        for cid, merges in (("mine", {"author": [merge()]}), ("review", {"reviewer": [merge(author=2, reviewers=(1,))]})):
            with self.subTest(cid):
                discussions = [{"notes": [note(1, body="which date?")]}, {"notes": [note(2, body="old", resolved=True)]},
                               {"notes": [note(3, author=2, resolvable=False, body="nice")]}]
                fake = self.gitlab_fake(discussions=discussions, single={7: merge(state="merged")}, **merges)
                s, live = self.whole_run(fake, cid, self.listing())
                self.assertEqual(self.by_pm(live), ["which date?"])
                self.assertIn("d0", s.record("gitlab", "acme/web/shop!7")["data"]["open_discussions"])
                self.assertNotIn("d1", s.record("gitlab", "acme/web/shop!7")["data"]["open_discussions"])
                discussions[0]["notes"] = [note(1, body="which date?", resolved=True)]
                for _ in range(2):
                    self.assertEqual(self.by_pm(self.whole_run(fake, cid, self.listing())[1]), [])
                merged = gitlab.collect(self.gitlab_customer(self.gitlab_fake(single={7: merge(state="merged")})), "", NOW,
                                        ("acme/web/shop!7",))[0]
                self.assertNotIn("open_discussions", merged[0]["data"])

    def test_only_the_resolved_discussion_counts(self):
        a, b = [note(1, body="in A")], [note(2, body="in B"), note(3, body="in both")]
        fake = self.gitlab_fake(author=[merge()], discussions=[{"notes": a}, {"notes": b}])
        s, live = self.whole_run(fake, ask=self.listing())
        self.assertEqual(self.by_pm(live), ["in A", "in B", "in both"])
        s.update_item(live[-1]["id"], "pm", records=[s.record("gitlab", "acme/web/shop!7/note/1")])

        def left():
            return self.by_pm(self.whole_run(fake, ask=self.listing())[1])
        a[:] = [note(1, body="in A", resolved=True)]
        self.assertEqual(left(), ["in B", "in both"])
        with mock.patch.object(self, "listing", lambda: None):          # the PM finds nothing in my answer
            b.append(note(4, author=1, ts=NOW - 60, body="Friday"))     # one resolved and one answered
            self.assertEqual(left(), [])

    def test_resolved_closes_waiting_on_them(self):
        a, b, plain = [note(1, author=1, body="in A")], [note(2, author=1, body="in B")], [note(3, author=1, resolvable=False, body="plain")]
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=[{"notes": n} for n in (a, b, plain)])
        ask = self.listing("waiting_on_them")
        s, live = self.whole_run(fake, ask=ask)
        self.assertEqual(self.by_pm(live), ["in A", "in B", "plain"])
        s.update_item(live[-2]["id"], "pm", records=[s.record("gitlab", "acme/web/shop!7/note/1")])     # B is about A too
        to_do = s.add_item("to_do", "promised", live[0]["thread"], [s.record("gitlab", "acme/web/shop!7/note/1")])
        a[:] = [note(1, author=1, body="in A", resolved=True)]
        self.assertEqual(self.by_pm(self.whole_run(fake, ask=ask)[1]), ["in B", "plain", "promised"])
        b[:] = [note(2, author=1, body="in B", resolved=True)]
        for _ in range(2):          # a comment that cannot be resolved is not resolved
            self.assertEqual(self.by_pm(self.whole_run(fake, ask=ask)[1]), ["plain", "promised"])
        self.assertIn(to_do, [i["id"] for i in self.live(s)])

    def test_undo_of_a_resolved_question_lasts(self):
        for part, author in (("waiting_on_you", 2), ("waiting_on_them", 1)):
            with self.subTest(part):
                notes, cid = [note(1, author=author, body="which date?")], part.replace("_", "-")
                opened, single = [merge(author=2, reviewers=(1,))], {}
                fake = self.gitlab_fake(reviewer=opened, discussions=[{"notes": notes}], single=single)
                ask = self.listing(part)
                item, = [i["id"] for i in self.whole_run(fake, cid, ask)[1] if i["made_by"] == "pm"]
                notes[:] = [note(1, author=author, body="which date?", resolved=True)]
                s, live = self.whole_run(fake, cid, ask)
                self.assertEqual(self.by_pm(live), [])
                s.act(item, "reopen")
                for _ in range(2):
                    self.assertEqual(self.by_pm(self.whole_run(fake, cid, ask)[1]), ["which date?"])
                if part == "waiting_on_you":
                    notes.append(note(2, author=1, ts=time.time() + 60, resolved=True, body="Friday"))
                else:
                    single[7] = {**opened.pop(), "state": "merged"}
                self.assertEqual(self.by_pm(self.whole_run(fake, cid, ask)[1]), [])

    def test_failed_gitlab_closes_nothing(self):
        notes = [note(1, body="which date?")]
        fake = self.gitlab_fake(author=[merge()], discussions=[{"notes": notes}])
        self.customer(me={"gitlab": 1}, sources={"gitlab": {"url": fake.url}})

        def once(ask, source=gitlab.collect):
            result = run.run("acme", self.base, NOW, {"gitlab": source}, ask)
            s = store.Store(config.load("acme", self.base))
            self.addCleanup(s.close)
            return result["failed"], self.by_pm(i for i in s.items(math.inf) if i["state"] != "closed")

        def down(*args):
            raise http.SourceError("GitLab could not be reached")

        def unsaved(*args):
            records, position, meta = gitlab.collect(*args)
            return records, position, {**meta, "x": {1}}                # a set is not JSON
        # judged only in the run that saw it resolved, so the stored list already says so
        self.assertEqual(once(lambda *args: ({"records": []}, 0.01)), ([], []))
        notes[:] = [note(1, body="which date?", resolved=True)]
        self.assertEqual(once(self.listing()), ([], ["which date?"]))
        for source in (down, unsaved):
            self.assertEqual(once(self.listing(), source), (["gitlab"], ["which date?"]))
        self.assertEqual(once(self.listing()), ([], []))

    def test_items_show_their_discussion(self):
        discussions, asked = [{"notes": [note(1, body="which date?")]}], []
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))], discussions=discussions)

        def ask(customer, payload, budget):
            asked.append(payload)
            return {"records": [{"record": m["record"], "part": "waiting_on_you", "summary": m["text"]} for m in payload["new"]]}, 0.01
        self.whole_run(fake, ask=ask)
        discussions.append({"notes": [note(2, body="which colour?")]})
        self.whole_run(fake, ask=ask)
        review, question = sorted(asked[1]["items"], key=lambda i: "id" in i)
        self.assertEqual((question["summary"], question["discussions"]), ("which date?", ["d0"]))
        self.assertNotIn("discussions", review)

    def test_slow_answer_is_cut_off(self):
        fake = Fake(self, lambda path, query: (200, {"words": "x" * 30}, {"X-Slow": "1"}))
        started = time.monotonic()
        with mock.patch.object(http, "TIMEOUT", 0.5):
            with self.assertRaisesRegex(http.SourceError, "in time"):
                http.get_json(fake.url, "/x", {}, {})
        self.assertLess(time.monotonic() - started, 2)

    def test_jira_follows_every_page(self):
        broken = []

        def answer(path, query):
            if path == "/rest/api/3/search/jql":
                if query["jql"].startswith("updated"):
                    return 200, {"issues": [issue("SHOP-1")], "isLast": True}, {}
                if "labels" in query["jql"]:
                    return 200, {"issues": [], "isLast": True}, {}
                if query.get("nextPageToken") != "p2":
                    return 200, {"issues": [issue("SHOP-1")], "nextPageToken": "p2", "isLast": False}, {}
                return (500, {}, {}) if broken else (200, {"issues": [issue("SHOP-2")], "isLast": True}, {})
            start = int(query["startAt"])
            return 200, {"startAt": start, "total": 2, "comments": [comment(str(10 + start))]}, {}

        fake = Fake(self, answer)
        records, position, meta = jira.collect(self.jira_customer(fake), "", NOW)
        self.assertEqual(sorted(r["key"] for r in records),
                         ["SHOP-1", "SHOP-1/comment/10", "SHOP-1/comment/11", "SHOP-2"])
        self.assertEqual((float(position), meta), (NOW, {}))
        searches = [q["jql"] for p, q, _ in fake.seen if p.endswith("/jql")]
        self.assertIn('updated >= "-20161m"', searches[-1])         # 14 days on the first run
        del fake.seen[:]
        jira.collect(self.jira_customer(fake), str(NOW - DAY), NOW)
        self.assertIn('updated >= "-1501m"', fake.seen[-3][1]["jql"])   # since the last run, and an hour
        broken.append(1)                        # half an answer is no answer
        with self.assertRaisesRegex(http.SourceError, r"^Jira .*\(500\)"):
            jira.collect(self.jira_customer(fake), "", NOW)

    def test_jira_ticket_times(self):
        fake = self.jira_fake(mine=[issue(sprints=("closed", "active"), updated=NOW - 90)],
                              team=[issue("SHOP-2", assignee=None, sprints=("closed",))])
        first, second = jira.collect(self.jira_customer(fake), "", NOW)[0]
        self.assertEqual(first, {
            "source": "jira", "key": "SHOP-142", "thread": "SHOP-142", "kind": "ticket", "author": "Anna",
            "mine": False, "ts": NOW - 90, "link": fake.url + "/browse/SHOP-142", "text": "Fix the basket",
            "data": {"status": "To Do", "category": "new", "priority": "Medium", "in_sprint": True,
                     "assignee": "me-1", "creator": "anna-1", "created": NOW - 5 * DAY}})
        self.assertEqual((second["data"]["in_sprint"], second["data"]["assignee"]), (False, ""))
        headers = fake.seen[0][2]
        self.assertEqual(headers["Authorization"], "Basic bWVAZXhhbXBsZS50ZXN0Om1hZGUtdXAtdG9rZW4tMTIz")

    def test_jira_comment_text_from_document_format(self):
        body = {"type": "doc", "version": 1, "content": [
            {"type": "paragraph", "content": [{"type": "mention", "attrs": {"id": "me-1", "text": "@Me"}},
                                              {"type": "text", "text": " two things:"}]},
            {"type": "bulletList", "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}
                for text in ("the price", "the total")]},
            {"type": "paragraph", "content": [{"type": "text", "text": "thanks"}, {"type": "hardBreak"},
                                              {"type": "inlineCard", "attrs": {"url": "https://example.test/x"}}]}]}
        mine = dict(comment("2", author="me-1"), body=None)
        old = comment("3", ts=NOW - 20 * DAY)               # before the window: not collected
        fake = self.jira_fake(involved=[issue()], comments={"SHOP-142": [dict(comment("1"), body=body), mine, old]})
        _, message, own = jira.collect(self.jira_customer(fake), "", NOW)[0]
        self.assertEqual(message, {
            "source": "jira", "key": "SHOP-142/comment/1", "thread": "SHOP-142", "kind": "message",
            "author": "anna-1", "mine": False, "ts": NOW - 60,
            "link": fake.url + "/browse/SHOP-142?focusedCommentId=1",
            "text": "@Me two things:\nthe price\nthe total\nthanks\nhttps://example.test/x", "data": {}})
        self.assertEqual((own["mine"], own["text"]), (True, ""))

    def test_jira_position_later_than_now_counts_as_unknown(self):
        found = {"SHOP-142": [comment("1", ts=NOW - 10 * DAY), comment("2", ts=NOW - 60)]}
        fake = self.jira_fake(involved=[issue()], comments=found)
        for position, read in ((NOW - DAY, ["2"]), (NOW, ["2"]), (NOW + 60, ["1", "2"]), (NOW + 365 * DAY, ["1", "2"])):
            records, after, _ = jira.collect(self.jira_customer(fake), str(position), NOW)
            self.assertEqual(([r["key"].rpartition("/")[2] for r in records[1:]], after), (read, str(NOW)), position)

    def test_jira_comment_that_is_nested_too_deeply_has_a_placeholder(self):
        """json itself gives up at about 500 levels on Python 3.9; a later one gives up in plain()."""
        for levels in (400, 1200, 5000):
            deep = b'{"type":"bulletList","content":[' * levels + b'{"type":"text","text":"deep [ \\" {"}' + b"]}" * levels
            normal = [json.dumps(comment(n, text='and "this" { [ \\')).encode() for n in ("1", "3")]
            page = b'{"startAt":0,"total":3,"comments":[%s,%s,%s]}' % (
                normal[0], json.dumps(dict(comment("2"), body="BODY")).encode().replace(b'"BODY"', deep), normal[1])
            fake = self.jira_fake(involved=[issue()], comments={"SHOP-142": page})
            texts = [r["text"] for r in jira.collect(self.jira_customer(fake), "", NOW)[0]]
            said = "(this comment could not be read, open it in Jira)" if levels > 400 else 'deep [ " {'
            self.assertEqual(texts, ["Fix the basket", 'and "this" { [ \\', said, 'and "this" { [ \\'], levels)

    def test_long_string_beside_a_deep_part_costs_little_memory(self):
        real, long = json.loads, ("x" * 998 + "\\n") * 20000         # 20 MB, with a line end now and then
        text = '["%s", %s1%s]' % (long, '{"a":' * 300, "}" * 300)
        calls = []

        def loads(value):
            calls.append(1)
            if len(calls) == 1:
                raise RecursionError        # a later Python reads this depth without help
            return real(value)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with mock.patch.object(http.json, "loads", loads):
            got = http.parse_json(text)
        self.assertLess(tracemalloc.get_traced_memory()[1], 200e6)
        self.assertEqual((len(got[0]), http.CUT in json.dumps(got[1])), (999 * 20000, True))

    def test_jira_reads_known_tickets_that_no_query_returned(self):
        fake = self.jira_fake(mine=[issue("SHOP-1")], single={
            "SHOP-2": issue("SHOP-2", assignee="anna-1"), "SHOP-3": issue("SHOP-3", category="done")})
        known = ("SHOP-1", "SHOP-2", "SHOP-3", "SHOP-4", "../../2/myself", "SHOP-5\n", "acme/web/shop!7",
                 "/w/acme/board.md#SHOP-6")
        records = jira.collect(self.jira_customer(fake), "", NOW, known)[0]
        self.assertEqual({r["key"]: (r["data"]["assignee"], r["data"]["category"]) for r in records},
                         {"SHOP-1": ("me-1", "new"), "SHOP-2": ("anna-1", "new"), "SHOP-3": ("me-1", "done")})
        self.assertEqual([p for p in fake.paths() if "/issue/" in p],
                         ["/rest/api/3/issue/SHOP-%d" % n for n in (2, 3, 4)])
        fake = self.jira_fake(mine=[issue("SHOP-1/../../x")])
        with self.assertRaises(http.SourceError):           # a key from an answer is checked too
            jira.collect(self.jira_customer(fake), "", NOW)

    def test_gitlab_follows_every_page(self):
        broken = []

        def answer(path, query):
            page = int(query["page"])
            if path == "/api/v4/merge_requests":
                if "reviewer_id" in query:
                    return 200, [merge(7)], {"X-Next-Page": ""}
                if broken and page == 2:
                    return 502, {}, {}
                return 200, [merge(6 + page)], {"X-Next-Page": "2" if page == 1 else ""}
            return 200, [{"id": "d%d" % page, "notes": [note(100 * int(path.split("/")[-2]) + page)]}], {
                "X-Next-Page": "2" if page == 1 else ""}

        fake = Fake(self, answer)
        records, position, meta = gitlab.collect(self.gitlab_customer(fake), "", NOW)
        self.assertEqual(sorted(r["key"] for r in records), [
            "acme/web/shop!7", "acme/web/shop!7/note/701", "acme/web/shop!7/note/702",
            "acme/web/shop!8", "acme/web/shop!8/note/801", "acme/web/shop!8/note/802"])
        self.assertEqual((float(position), meta), (NOW, {}))
        self.assertIn("/api/v4/projects/acme%2Fweb%2Fshop/merge_requests/8/discussions", fake.paths())
        self.assertEqual(fake.seen[0][2]["Private-Token"], TOKEN)
        broken.append(1)
        with self.assertRaisesRegex(http.SourceError, r"^GitLab .*\(502\)"):
            gitlab.collect(self.gitlab_customer(fake), "", NOW)

    def test_gitlab_time_ignores_my_own_notes(self):
        discussions = [
            {"notes": [note(1, ts=NOW - 3 * DAY), note(2, author=1, ts=NOW - 60)]},                 # I answered
            {"notes": [note(3, ts=NOW - 2 * DAY, resolved=True)]},
            {"notes": [note(4, ts=NOW - 30, system=True, resolvable=False, body="added 1 commit")]},
            {"notes": [note(5, author=1, ts=NOW - 10, resolvable=False, body="ping")]}]
        fake = self.gitlab_fake(author=[merge()], discussions=discussions)
        records = gitlab.collect(self.gitlab_customer(fake), "", NOW)[0]
        self.assertEqual(records[0], {
            "source": "gitlab", "key": "acme/web/shop!7", "thread": "acme/web/shop!7", "kind": "mr", "author": "Me",
            "mine": True, "ts": NOW - 2 * DAY, "link": fake.url + "/acme/web/shop/-/merge_requests/7",
            "text": "Add the basket", "data": {"state": "opened", "mine": True, "reviewer_me": False,
                                               "has_reviewer": True, "open_notes_for_me": False,
                                               "review_asked_at": None, "open_discussions": ["d0", "d3"],
                                               "created": NOW - 5 * DAY}})
        # what others wrote in unresolved discussions, and what I wrote anywhere
        self.assertEqual([(r["key"][-7:], r["kind"], r["mine"], r["thread"]) for r in records[1:]], [
            ("/note/1", "message", False, "acme/web/shop!7"), ("/note/2", "message", True, "acme/web/shop!7"),
            ("/note/5", "message", True, "acme/web/shop!7")])
        self.assertEqual((records[1]["text"], records[1]["ts"], records[1]["link"]), (
            "please rename this", NOW - 3 * DAY, records[0]["link"] + "#note_1"))
        discussions[0]["notes"].pop()           # now the last word there is not mine
        record = gitlab.collect(self.gitlab_customer(fake), "", NOW)[0][0]
        self.assertTrue(record["data"]["open_notes_for_me"])
        fake = self.gitlab_fake(reviewer=[merge(author=2, reviewers=(1,))])
        record, = gitlab.collect(self.gitlab_customer(fake), "", NOW)[0]
        self.assertEqual((record["ts"], record["data"]["reviewer_me"], record["mine"]), (NOW - 5 * DAY, True, False))

    def test_gitlab_reads_known_merge_requests_that_no_query_returned(self):
        fake = self.gitlab_fake(author=[merge(7)], single={8: merge(8, state="merged")})
        known = ("acme/web/shop!7", "acme/web/shop!8", "acme/web/shop!9", "acme/../shop!8", "acme/web/shop!8/x",
                 "SHOP-1")
        records = gitlab.collect(self.gitlab_customer(fake), "", NOW, known)[0]
        self.assertEqual([(r["key"], r["data"]["state"]) for r in records],
                         [("acme/web/shop!7", "opened"), ("acme/web/shop!8", "merged")])
        self.assertEqual([p.split("%2Fshop/")[1] for p in fake.paths() if "/projects/" in p],
                         ["merge_requests/8", "merge_requests/9", "merge_requests/7/discussions"])

    def test_azure_gets_its_token_from_az(self):
        fake, asked = self.azure_fake(), self.base / "asked"
        for tenant, more in ((None, ""), ("acme.example", " --tenant acme.example")):
            customer = self.azure_customer(fake, **({"tenant": tenant} if tenant else {}))
            # what it is asked, and that nothing can be typed to it
            self.az('echo "$*" >> %s; cat >> %s; echo %s' % (asked, asked, TOKEN))
            azure.collect(customer, "", NOW)
            self.assertEqual(asked.read_text(), "account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798"
                                                " --query accessToken --output tsv%s\n" % more)
            self.assertEqual(fake.seen[-1][2]["Authorization"], "Bearer " + TOKEN)
            asked.unlink()

    def test_azure_says_what_is_wrong_before_it_asks_anything(self):
        fake = self.azure_fake()
        customer = self.azure_customer(fake)

        def said(customer=customer):
            with self.assertRaises(http.SourceError) as caught:
                azure.collect(customer, "", NOW)
            shown = "".join(traceback.format_exception(type(caught.exception), caught.exception,
                                                       caught.exception.__traceback__))
            self.assertNotIn("hunter2", shown)
            self.assertEqual(fake.seen, [])
            return str(caught.exception)
        for script in ("echo hunter2; echo hunter2 >&2; exit 1", "exit 0", "echo 'hunter2 and more'"):
            self.az(script)
            self.assertEqual(said(), "Azure DevOps is not signed in: run az login in a terminal", script)
        for broken, text in ((FileNotFoundError("az"), "Azure DevOps needs the Azure command line, and az was not found: "
                                                      "install it, then run az login"),
                             (subprocess.TimeoutExpired("az", 60, output="hunter2"),
                              "Azure DevOps got no token: the Azure command line (az) took too long")):
            with mock.patch.object(azure.subprocess, "run", side_effect=broken):
                self.assertEqual(said(), text)
        settings = customer["sources"]["azure"]
        for wrong, more in (("sources.azure.url", {"url": ""}), ("sources.azure.project", {"project": ".."}),
                            ("sources.azure.project", {"project": 5}), ("sources.azure.tenant", {"tenant": "--debug"}),
                            ("sources.azure.skip_users", {"skip_users": ANNA})):
            self.assertIn(wrong, said({**customer, "sources": {"azure": {**settings, **more}}}))
        self.assertIn("me.azure", said({**customer, "me": {}}))

    def test_azure_sends_its_token_to_azure_devops_only(self):
        customer = self.azure_customer(self.azure_fake())

        def said(url):
            with mock.patch.object(azure.subprocess, "run", side_effect=FileNotFoundError("az")) as az:
                with self.assertRaises(http.SourceError) as caught:
                    azure.collect({**customer, "sources": {"azure": {"url": url}}}, "", NOW)
            return str(caught.exception), az.called
        for url in ("https://dev.azure.com/acme", "https://acme.visualstudio.com", "https://Acme.VisualStudio.com/"):
            self.assertEqual(said(url)[1], True, url)
        for url in ("https://example.test/acme", "http://dev.azure.com/acme", "https://dev.azure.com.example.test/acme",
                    "https://visualstudio.com", "https://a.b.visualstudio.com", "https://acme.visualstudio.com.example.test",
                    "https://dev.azure.com@example.test", "https://me@dev.azure.com/acme", "https://dev.azure.com:8443/acme",
                    "https://dev.azure.com:x/acme", "https://[acme"):
            self.assertEqual(said(url), ("Azure DevOps needs sources.azure.url in customer.json to be https://dev.azure.com/"
                                         "<organisation> or https://<organisation>.visualstudio.com", False), url)

    def test_azure_a_sign_in_page_means_not_signed_in(self):
        fake = self.azure_fake()
        customer = self.azure_customer(fake)
        page = b"<!DOCTYPE html><title>Sign In</title>"
        for answer in ((203, page, {"Content-Type": "text/html"}), (200, page, {"Content-Type": "text/html"}),
                       (203, {}, {}), (302, {}, {"Location": "https://login.example/"})):
            fake.who["/_apis/connectionData"] = answer
            with self.assertRaises(http.SourceError) as caught:
                azure.collect(customer, "", NOW)
            self.assertEqual(str(caught.exception), "Azure DevOps is not signed in: run az login in a terminal", answer)
        behind = self.gitlab_fake(author=[merge()])
        behind.who["/api/v4/user"] = (203, {"id": 1, "username": "me"}, {})
        self.assertEqual(len(gitlab.collect(self.gitlab_customer(behind), "", NOW)[0]), 1)

    def test_azure_follows_every_page(self):
        mine = [pull(n) for n in range(1, 102)]
        fake = self.azure_fake(author=mine, reviewer=[pull(1), pull(200, author=ANNA)])
        records = azure.collect(self.azure_customer(fake), "", NOW)[0]
        self.assertEqual(sorted(int(r["key"].rsplit(" ", 1)[1]) for r in records), list(range(1, 102)) + [200])
        first = records[0]
        self.assertEqual((first["key"], first["thread"], first["link"], first["text"], first["author"]), (
            "web.app PR 1", "web.app PR 1", fake.url + "/Web%20Shop/_git/web.app/pullrequest/1", "Add the basket", "Me"))
        lists = [(path, q["$skip"]) for path, q, _ in fake.seen if path.endswith("/pullrequests")]
        self.assertEqual(lists, [("/Web%20Shop/_apis/git/pullrequests", skip) for skip in ("0", "100", "0")])
        self.assertEqual({(q.get("searchCriteria.status"), q.get("api-version")) for path, q, _ in fake.seen
                          if path.endswith("/pullrequests")}, {("active", "7.1")})
        self.assertIn("/Web%20Shop/_apis/git/repositories/repo-1/pullRequests/1/threads", fake.paths())
        later = self.azure_fake(author=mine[:100])
        usual = later.answer
        later.answer = lambda path, query: (200, {"value": [mine[99]]}, {}) if query.get("$skip") == "100" else usual(path, query)
        self.assertEqual(len(azure.collect(self.azure_customer(later), "", NOW)[0]), 100)
        # without a project: all of them, and the project is part of the key
        fake = self.azure_fake(author=[pull(repository="web app")])
        record, = azure.collect(self.azure_customer(fake, project=None), "", NOW)[0]
        self.assertEqual((record["key"], record["link"]), (
            "Web Shop/web app PR 7", fake.url + "/Web%20Shop/_git/web%20app/pullrequest/7"))
        self.assertIn("/_apis/git/pullrequests", fake.paths())
        merged = azure.collect(self.azure_customer(self.azure_fake(single={7: pull(status="completed", repository="web app")}),
                                                   project=None), "", NOW, (record["key"],))[0]
        self.assertEqual([(r["key"], r["data"]["state"]) for r in merged], [("Web Shop/web app PR 7", "merged")])

    def test_azure_threads_and_their_comments(self):
        threads = [
            azure_thread(1, azure_comment(1, ts=NOW - 3 * DAY, body="@<%s> and @<%s>, ask @<%s> or @<%s>"
                                          % (ME.upper(), ANNA, BEN, STRANGER.replace("ff", "ee"))),
                         azure_comment(2, ME, NOW - 2 * DAY, "done")),
            azure_thread(2, azure_comment(1, ts=NOW - 60), status="fixed"),
            azure_thread(3, azure_comment(1, ts=NOW - 50), isDeleted=True),
            azure_thread(4, azure_comment(1, ts=NOW - 40, isDeleted=True), status="pending"),
            system_thread(5, "RefUpdate", ANNA, NOW - 30),
            azure_thread(6, azure_comment(1, ME, NOW - 20, "ping"), status=None),
            azure_thread(7, azure_comment(1, STRANGER, NOW - 10, "build failed")),
            azure_thread(8, azure_comment(1, ME, NOW - 5, "I did"), status="wontFix"),
            azure_thread(9, azure_comment(1, ts=NOW - 4 * DAY, kind="codeChange"), status="byDesign"),
            azure_thread(10, azure_comment(1, ts=NOW - 5 * DAY, body="for your information"), status=None),
            azure_thread(11, dict(azure_comment(1, ts=NOW - 6 * DAY), author=None), status="fixed")]
        for digits, thread in ((0, threads[0]), (3, threads[1])):
            thread["comments"][0]["publishedDate"] = azure_time(NOW - (3 * DAY if digits == 0 else 60), digits)
        fake = self.azure_fake(author=[pull(reviewers=[voter(BEN)])], threads=threads)
        records = azure.collect(self.azure_customer(fake, skip_users=[STRANGER.upper()]), "", NOW)[0]
        record, messages = records[0], records[1:]
        self.assertEqual(record["data"]["open_discussions"], ["1", "10", "6"])
        self.assertFalse(record["data"]["open_notes_for_me"])          # the last word in every open one is mine
        self.assertEqual(record["ts"], int(NOW - 60) + 0.123)          # not moved by my own or by a system text
        self.assertEqual([(r["key"], r["kind"], r["mine"], r["data"]["discussion"]) for r in messages], [
            ("web.app PR 7/note/1.1", "message", False, "1"), ("web.app PR 7/note/1.2", "message", True, "1"),
            ("web.app PR 7/note/6.1", "message", True, "6"), ("web.app PR 7/note/8.1", "reply", True, "8")])
        self.assertEqual((messages[0]["text"], messages[0]["ts"], messages[0]["author"], messages[0]["link"]), (
            "@you and @someone, ask @someone or @someone", NOW - 3 * DAY, "Anna Smith", record["link"] + "?discussionId=1"))
        self.assertAlmostEqual(messages[1]["ts"], NOW - 2 * DAY + 0.123456)
        threads[0]["comments"].pop()
        record = azure.collect(self.azure_customer(fake), "", NOW)[0][0]
        self.assertTrue(record["data"]["open_notes_for_me"])

    def run_azure(self, s, fake):
        """One run with the real Azure DevOps source and the rules: the live items of the rules."""
        records = azure.collect(self.azure_customer(fake), "", NOW, self.known(s))[0]
        self.run_rules(s, records)
        return [(i["part"], i["group"], i["summary"].split(": ", 1)[1].rsplit(".", 1)[0]) for i in self.live(s)
                if i["state"] != "closed"]

    def test_azure_votes_on_my_pull_request(self):
        s, waiting = self.open(), [("waiting_on_them", "", "waiting for the review")]
        approved = [("to_do", "in_progress", "approved, not completed yet")]
        for reviewers, expected in (
                ([voter(ANNA), voter(BEN, 10)], waiting),
                ([voter(ANNA, 10), voter(BEN, 5)], approved),
                ([voter(ANNA, -5), voter(BEN, 10)], [("waiting_on_you", "", "a reviewer waits for your changes")]),
                ([voter(ANNA, -10), voter(BEN, -5)], [("waiting_on_you", "", "a reviewer rejected it")]),
                ([voter(ANNA, 5), voter(BEN, 0, hasDeclined=True), voter(ME, 0)], approved),
                ([voter(STRANGER, 0, isContainer=True), voter(ANNA, 10)], waiting),
                ([voter(ME, 0)], [("to_do", "in_progress", "no reviewer yet")])):
            fake = self.azure_fake(author=[pull(reviewers=reviewers)])
            self.assertEqual(self.run_azure(s, fake), expected, reviewers)
        # asked for changes: what I write does not take that away, only the vote
        fake = self.azure_fake(author=[pull(reviewers=[voter(ANNA, -5)])],
                               threads=[azure_thread(1, azure_comment(1, ME, NOW - 60), status=None)])
        for _ in range(2):
            self.assertEqual(self.run_azure(s, fake), [("waiting_on_you", "", "a reviewer waits for your changes")])

    def test_azure_review_asked_of_me(self):
        asked = [("waiting_on_you", "", "review asked")]
        for reviewers, more in (([voter(ME, 0, hasDeclined=True)], {}), ([voter(ME)], {"isDraft": True}),
                                ([voter(ME, 0, isContainer=True)], {}), ([voter(ME, 5)], {}), ([voter(BEN)], {})):
            fake = self.azure_fake(reviewer=[pull(author=ANNA, reviewers=reviewers, **more)])
            self.assertEqual(self.run_azure(self.open(), fake), [], (reviewers, more))
        # my vote answers it, without a comment
        s, mine = self.open("vote"), voter(ME)
        fake = self.azure_fake(reviewer=[pull(author=ANNA, reviewers=[mine])])
        self.assertEqual(self.run_azure(s, fake), asked)
        mine["vote"] = -5
        self.assertEqual(self.run_azure(s, fake), [])
        mine["vote"] = 0        # reset, and Azure DevOps says nothing about it in a thread
        for _ in range(2):
            self.assertEqual(self.run_azure(s, fake), asked)

    def review(self, cid):
        """A pull request of Anna's on which I commented 900 seconds ago. Returns its parts, to change them."""
        s, me = self.open(cid), voter(ME)
        pr = pull(author=ANNA, reviewers=[me])
        threads = [azure_thread(1, azure_comment(1, ME, NOW - 900), status=None)]
        fake = self.azure_fake(reviewer=[pr], threads=threads, single={7: pr})
        return s, fake, pr, me, threads

    def comes_back_once(self, s, fake, threads, answered_at=None):
        """The review is on the list, stays one item, and after "done" or a comment of mine it stays away."""
        asked = [("waiting_on_you", "", "review asked")]
        for _ in range(3):
            self.assertEqual(self.run_azure(s, fake), asked)
        if answered_at:
            threads.append(azure_thread(2, azure_comment(1, ME, answered_at), status=None))
        else:
            item, = [i for i in self.live(s) if i["state"] != "closed"]
            s.act(item["id"], "done")
        for _ in range(2):
            self.assertEqual(self.run_azure(s, fake), [])

    def test_azure_review_asked_after_my_comment(self):
        added = system_thread(10, "ReviewersUpdate", ANNA, NOW - 800, (ME, ANNA),
                              CodeReviewReviewersUpdatedAddedIdentity="1", CodeReviewReviewersUpdatedByIdentity="2")
        published = system_thread(11, "IsDraftUpdate", ANNA, NOW - 800, (ANNA,),
                                  CodeReviewIsDraftNowSet=0, CodeReviewIsDraftUpdatedByIdentity="1")
        reactivated = system_thread(12, "StatusUpdate", ANNA, NOW - 800, CodeReviewStatus="Active")
        for name, event in (("added", added), ("published", published), ("reactivated", reactivated)):
            with self.subTest(name):        # no run saw what was before
                s, fake, pr, me, threads = self.review(name)
                threads.append(event)
                self.comes_back_once(s, fake, threads, answered_at=NOW - 700)
        # a run saw the pull request while it did not ask; a thread tells when that ended, or none does
        for name, before, event in (("draft", {"isDraft": True}, published), ("draft-silent", {"isDraft": True}, None),
                                    ("abandoned", {"status": "abandoned"}, reactivated),
                                    ("abandoned-silent", {"status": "abandoned"}, None)):
            with self.subTest(name):
                s, fake, pr, me, threads = self.review(name)
                if "status" in before:      # I commented and saw it asked, then it was abandoned
                    self.assertEqual(self.run_azure(s, fake), [])
                was = dict(pr)
                pr.update(before)
                for _ in range(2):
                    self.assertEqual(self.run_azure(s, fake), [])
                pr.clear()
                pr.update(was)
                threads += [event] if event else []
                self.comes_back_once(s, fake, threads, answered_at=NOW - 700 if event else None)
        # my vote went while it was a draft, and no thread says so
        s, fake, pr, me, threads = self.review("voted-draft")
        me["vote"] = 10
        self.assertEqual(self.run_azure(s, fake), [])
        me["vote"], pr["isDraft"] = 0, True
        self.assertEqual(self.run_azure(s, fake), [])
        pr["isDraft"] = False
        self.comes_back_once(s, fake, threads)
        # a draft that is published, or a removed one, is none of these
        for other in (system_thread(13, "IsDraftUpdate", ANNA, NOW - 800, CodeReviewIsDraftNowSet="1"),
                      system_thread(14, "ReviewersUpdate", ANNA, NOW - 800, (BEN,),
                                    CodeReviewReviewersUpdatedAddedIdentity="1"),
                      system_thread(15, "StatusUpdate", ANNA, NOW - 800, CodeReviewStatus="Completed")):
            s, fake, pr, me, threads = self.review("other%d" % other["id"])
            threads.append(other)
            self.assertEqual(self.run_azure(s, fake), [], other["properties"])

    def test_azure_a_reset_of_my_vote_asks_again(self):
        asked = [("waiting_on_you", "", "review asked")]
        cut = lambda ts: votes_reset(ts, BEN, voters=3)
        for name, reset, mine in (("listed", votes_reset(NOW - 700, BEN, ME), True),
                                  ("as-text", votes_reset(NOW - 700, ME, listed=json.dumps), True),
                                  ("cut", cut(NOW - 700), True),
                                  ("another", votes_reset(NOW - 700, BEN), False)):
            for seen in (True, False):          # whether a run saw my vote before it was reset
                with self.subTest(name, seen=seen):
                    s, fake, pr, me, threads = self.review("%s%d" % (name, seen))
                    self.assertEqual(self.run_azure(s, fake), [])
                    threads.append(voted(NOW - 800))
                    if seen:
                        me["vote"] = 10
                        self.assertEqual(self.run_azure(s, fake), [])
                    if mine:
                        me["vote"] = 0
                        threads.append(reset)
                        self.comes_back_once(s, fake, threads)
                        # later resets of others, also in a long list that I may not be on, change nothing
                        threads += [votes_reset(NOW - 100, BEN, tid=31)] + ([cut(NOW - 50)] if name == "cut" else [])
                        self.assertEqual(self.run_azure(s, fake), [])
                    else:
                        threads.append(reset)
                        for _ in range(2):
                            self.assertEqual(self.run_azure(s, fake), [])
        # a cut list counts only after a vote of mine
        s, fake, pr, me, threads = self.review("never-voted")
        threads.append(cut(NOW - 700))
        self.assertEqual(self.run_azure(s, fake), [])
        # what I wrote after the reset, and before the run that saw it, answers it
        s, fake, pr, me, threads = self.review("answered")
        me["vote"] = 10
        threads.append(voted(NOW - 1000))
        self.assertEqual(self.run_azure(s, fake), [])
        me["vote"] = 0
        threads.append(votes_reset(NOW - 950, ME))
        self.assertEqual(self.run_azure(s, fake), [])
        self.assertEqual(self.run_azure(s, fake), [])

    def test_azure_finished_and_renamed_pull_requests(self):
        for status, state in (("completed", "merged"), ("abandoned", "closed")):
            s = self.open(status)
            self.assertEqual(len(self.run_azure(s, self.azure_fake(author=[pull()]))), 1)
            fake = self.azure_fake(single={7: pull(status=status)})
            self.assertEqual(self.run_azure(s, fake), [])
            self.assertEqual(s.record("azure", "web.app PR 7")["data"]["state"], state)
            self.assertIn("/_apis/git/pullrequests/7", fake.paths())
        s = self.open("renamed")
        self.run_azure(s, self.azure_fake(author=[pull()]))
        renamed = pull(repository="shop.web")
        self.assertEqual(len(self.run_azure(s, self.azure_fake(author=[renamed]))), 1)
        self.assertEqual({i["thread"] for i in self.live(s) if i["state"] != "closed"}, {"shop.web PR 7"})
        # "project" taken out of the settings: the keys get the project in front
        records = azure.collect(self.azure_customer(self.azure_fake(author=[renamed]), project=None), "", NOW, ("shop.web PR 7",))[0]
        self.assertEqual([(r["key"], r["data"]["state"]) for r in records],
                         [("shop.web PR 7", "closed"), ("Web Shop/shop.web PR 7", "opened")])
        # a key that is not a pull request number here is left alone
        fake = self.azure_fake()
        self.assertEqual(azure.collect(self.azure_customer(fake), "", NOW, ("SHOP-1", "web.app!7", "a/../b PR 1", ".. PR 2"))[0], [])
        self.assertEqual([p for p in fake.paths() if "pullrequests/" in p], [])

    def test_resolved_counts_only_for_a_source_that_was_read(self):
        def sources(cid, down=()):
            def broken(*args):
                raise http.SourceError("could not be reached")
            found = {"gitlab": gitlab.collect, "azure": azure.collect}
            result = run.run(cid, self.base, NOW, {n: broken if n in down else f for n, f in found.items()}, self.listing())
            s = store.Store(config.load(cid, self.base))
            self.addCleanup(s.close)
            return result["failed"], sorted(i["summary"] for i in s.items(math.inf)
                                            if i["state"] != "closed" and i["made_by"] == "pm")
        notes, comments = [note(1, body="in GitLab?")], [azure_comment(1, body="in Azure?")]
        lab = self.gitlab_fake(author=[merge()], discussions=[{"notes": notes}])
        ops = self.azure_fake(author=[pull()], threads=[azure_thread(1, *comments)])
        self.az()
        self.customer(me={"gitlab": 1, "azure": ME},
                      sources={"gitlab": {"url": lab.url}, "azure": {"url": ops.url, "project": "Web Shop"}})
        self.assertEqual(sources("acme"), ([], ["in Azure?", "in GitLab?"]))
        # resolved in both, but only one of the two is read: that one's question goes, then the other's
        notes[0]["resolved"], comments[0] = True, azure_comment(1, body="in Azure?")
        ops.answer = self.azure_fake(author=[pull()], threads=[azure_thread(1, *comments, status="fixed")]).answer
        self.assertEqual(sources("acme", down=("gitlab",)), (["gitlab"], ["in GitLab?"]))
        self.assertEqual(sources("acme"), ([], []))

    def board(self, folder, text):
        path = self.base / folder / ".agent-work" / "board.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return str(path)

    def with_folders(self, *folders, cid="acme"):
        self.customer(cid, folders=[str(f) for f in folders])
        return config.load(cid, self.base)

    def test_nested_folder_belongs_to_the_other_customer(self):
        rows, w = "| Ticket | Status |\n|---|---|\n| %s | Doing |\n", self.base / "w"
        ours = self.board("w/shop", rows % "SHOP-142")
        theirs, back = self.board("w/globex/web", rows % "SECRET-7"), self.board("w/globex/acme", rows % "SHOP-7")
        similar = self.board("w/globex-old", rows % "SHOP-8")
        broken = self.board("w/globex/api", "no table")
        (self.base / "link").symlink_to(w)
        locked = w / "globex" / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)

        def boards_of(customer):
            records, _, meta = boards.collect(customer, "", NOW)
            return {r["data"]["path"] for r in records}, [p["path"] for p in meta["board_problems"]]
        self.with_folders(w / "globex", cid="globex")
        self.assertEqual(boards_of(self.with_folders(w, w / "globex" / "acme")), ({ours, back, similar}, []))
        through = {path.replace(str(w), str(self.base / "link")) for path in (ours, similar)}
        self.assertEqual(boards_of(self.with_folders("%s/" % (self.base / "link"))), (through, []))      # the same through a link
        locked.chmod(0o700)
        self.with_folders(w, w / "globex" / "acme")
        self.assertEqual(boards_of(config.load("globex", self.base)), ({theirs}, [broken]))
        # and in a whole run: what Jira is asked for, and what is saved
        self.customer(folders=[str(w)], sources={"jira": {}}, me={"jira": "me-1"})
        asked = []

        def tickets(customer, position, now, known=()):
            asked.extend(known)
            return [], str(now), {}
        run.run("acme", self.base, NOW, {"boards": boards.collect, "jira": tickets})
        self.assertEqual(set(asked), {"SHOP-142", "SHOP-8"})
        s = store.Store(config.load("acme", self.base))
        self.addCleanup(s.close)
        self.assertNotIn("globex/", "\n".join(s.db.iterdump()))

    def test_board_rows_of_every_ticket_table_under_the_folders(self):
        top = self.board("work", "# Board\n\n| Ticket | Title | Jira status | State |\n|---|:--|---|---|\n"
                         "| [SHOP-142](https://jira.example.test/browse/SHOP-142) | a \\| b | Done | merged |\n"
                         "| - | no ticket | Done | |\n\nnotes\n\n| Item | State |\n|---|---|\n| SHOP-9 | x |\n")
        deep = self.board("work/web", "| **Ticket** | Status |\n| --- | --- |\n| SHOP-7 follow-ups | **In review** |\n"
                          "```\n| Ticket | Status |\n|---|---|\n| SHOP-8 | Done |\n```\n")
        self.board("work/node_modules/x", "no table")
        records, position, meta = boards.collect(self.with_folders(self.base / "work"), "", NOW)
        self.assertEqual([(r["key"], r["data"]) for r in records], [
            ("SHOP-142", {"status": "Done", "path": top}), ("SHOP-7", {"status": "**In review**", "path": deep})])
        self.assertEqual((records[0]["source"], records[0]["kind"], records[0]["thread"]),
                         ("boards", "board", top + "#SHOP-142"))
        self.assertEqual((float(position), meta), (NOW, {"board_problems": []}))
        s = self.open()
        for record in records:
            self.assertEqual(s.put(record), "new")

    def test_board_without_status_table_is_an_error_not_empty(self):
        self.board("work", "| Ticket | Status |\n|---|---|\n| SHOP-1 | Done |\n")
        path = self.board("work/web", "| Ticket | Title |\n|---|---|\n| SHOP-2 | x |\n")
        customer = self.with_folders(self.base / "work")
        for content, error in ((b"| Ticket | Title |\n|---|---|\n", "no table with a Ticket and a Status column"),
                               (b"\xff\xfe broken", "cannot read the board")):
            Path(path).write_bytes(content)
            records, _, meta = boards.collect(customer, "", NOW)
            self.assertEqual([r["key"] for r in records], ["SHOP-1"])      # the good board still counts
            self.assertEqual(meta, {"board_problems": [{"path": path, "error": error}]})
        with self.assertRaisesRegex(http.SourceError, "gone"):      # a folder that is not there
            boards.collect(self.with_folders(self.base / "gone"), "", NOW)


NOBODY = "00000000-0000-4000-8000-0000000000cc"
KEEP = "agent-office-acme-devcenter"
ALLOWED = {"dev_center_list_work_items", "dev_center_list_comments", "dev_center_list_work_item_ask_rounds",
           "dev_center_list_mention_candidates"}


def work(number=1, status="backlog", assigned=ME, tester=None, creator=ANNA, updated=NOW - 60, **more):
    return {"workItemId": "10000000-0000-4000-8000-%012d" % number, "itemNumber": number, "title": "Title %d" % number,
            "description": "never read", "status": status, "priority": 3, "assignedToPersonGuid": assigned,
            "assigneeName": "Kim" if assigned == ME else None, "testerPersonGuid": tester, "testerName": None, "createdBy": creator,
            "creatorName": "Anna Smith", "createdAt": NOW - 5 * DAY, "updatedAt": updated, "kind": "work", "triageState": None, "handOff": None, **more}


def remark(cid, author=ANNA, body="can you check this", ts=NOW - 60, kind="person", mentions=(), edited=None):
    return {"commentId": cid, "body": body, "createdBy": author, "authorName": {ME: "Kim", ANNA: "Anna Smith"}.get(author, "Ben"),
            "authorKind": kind, "mentions": list(mentions), "createdAt": ts, "editedAt": edited}


def ask_round(number=1, *titles, state="open"):
    return {"roundId": "round-%d" % number, "roundNumber": number, "state": state, "openedAt": "2026-12-28T08:00:00.000Z",
            "asks": [{"title": t, "body": "Body of " + t, "options": [{"id": "a", "label": "Red"}, {"id": "b", "label": "Blue"}]}
                     for t in titles or ("Which colour?",)]}


class FakeCenter:
    """A stand-in for Dev Center: its sign-in, with refresh tokens that work once, and its reading tools. Like the
    real one it drops an argument it does not know and then returns everything."""

    def __init__(self, test):
        fake = self
        self.items, self.comments, self.rounds, self.people, self.areas = [], {}, {}, [], []
        self.log = []                   # everything that arrived, and what the Keychain saved, in this order
        self.calls, self.agents = [], []
        self.events, self.count = True, 0
        self.refresh, self.access, self.challenge, self.spent = None, None, None, []
        self.token_answer = None        # what the token address does instead: (status, data) or "nothing"
        self.tool_answer = lambda tool, arguments: None         # the same for a tool: (status, data) or a result
        self.moved = {}                 # addresses in the discovery that are changed
        self.blind = lambda asked: ""   # how it could not work out who acts, by the arguments: "null" or "missing"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.log.append("GET " + self.path)
                fake.agents.append(self.headers["User-Agent"])
                if self.path == "/.well-known/oauth-protected-resource/api/mcp":
                    return self.reply(200, {"resource": fake.url + "/api/mcp", "authorization_servers": [fake.url], **fake.moved.get("resource", {})})
                if self.path == "/.well-known/oauth-authorization-server":
                    at = fake.url + "/api/mcp/oauth/"
                    return self.reply(200, {"issuer": fake.url, "authorization_endpoint": at + "authorize", "token_endpoint": at + "token",
                                            "registration_endpoint": at + "register", "code_challenge_methods_supported": ["S256"],
                                            **fake.moved.get("server", {})})
                self.reply(404, {})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                fake.agents.append(self.headers["User-Agent"])
                if self.path == "/api/mcp/oauth/register":
                    fake.log.append("register")
                    fake.registered = json.loads(body)
                    return self.reply(201, {"client_id": "client-1"})
                if self.path == "/api/mcp/oauth/token":
                    return self.token(dict(urllib.parse.parse_qsl(body)))
                assert self.path == "/api/mcp", self.path
                asked = json.loads(body)
                tool, arguments = asked["params"]["name"], asked["params"]["arguments"]
                fake.log.append(tool)
                fake.calls.append((tool, arguments))
                assert asked["method"] == "tools/call" and self.headers["Accept"] == "application/json, text/event-stream"
                if self.headers["Authorization"] != "Bearer %s" % fake.access:
                    return self.reply(401, {"error": "Unauthorized"})
                got = fake.tool_answer(tool, arguments)
                if isinstance(got, tuple):
                    return self.reply(*got)
                if got is None:
                    data = getattr(fake, tool)(**arguments)
                    got = {"isError": False, "structuredContent": data} if data is not None else \
                        {"isError": True, "structuredContent": {"error": "Work item not found"}}
                text = json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": got})
                self.reply(200, "event: message\ndata: %s\n\n" % text if fake.events else text)

            def token(self, form):
                fake.log.append("token " + form["grant_type"])
                fake.form = form
                if fake.token_answer == "nothing":
                    fake.refresh = "refresh-nobody-got"
                    return self.close_connection
                if fake.token_answer:
                    return self.reply(*fake.token_answer)
                if form["grant_type"] == "refresh_token":
                    if form["refresh_token"] in fake.spent:
                        fake.refresh = None             # sent twice: the connection ends
                    right = fake.refresh is not None and form["refresh_token"] == fake.refresh
                    fake.spent.append(form["refresh_token"])
                else:
                    proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                    right = form["code"] == "code-1" and proof == fake.challenge
                if not right or form["client_id"] != "client-1" or form["resource"] != fake.url + "/api/mcp":
                    return self.reply(400, {"error": "invalid_grant"})
                fake.count += 1
                fake.refresh, fake.access = "refresh-%d" % fake.count, "access-%d" % fake.count
                self.reply(200, {"access_token": fake.access, "refresh_token": fake.refresh, "token_type": "Bearer", "expires_in": 3600})

            def reply(self, status, data):
                body = (data if isinstance(data, str) else json.dumps(data)).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        self.url = "http://127.0.0.1:%d" % server.server_address[1]

    def dev_center_list_work_items(self, mine=False, myAreas=False, status=None, ids=None, sort="priority", limit=50, offset=0, **dropped):
        found = [i for i in self.items if (not mine or ME in (i["assignedToPersonGuid"], i["testerPersonGuid"]))
                 and (not myAreas or i["itemNumber"] in self.areas) and status in (None, i["status"])
                 and (ids is None or i["workItemId"] in ids)]
        found.sort(key=lambda i: -i["updatedAt"] if sort == "updated" else i["itemNumber"])
        page, blind = [dict(i) for i in found[offset:offset + limit]], self.blind({"mine": mine, "ids": ids, "sort": sort})
        for item in page if blind else ():
            item.pop("handOff") if blind == "missing" else item.update(handOff=None)
        return {"items": page, "total": len(found), "isAdmin": False}

    def number(self, workItemId):
        return next((i["itemNumber"] for i in self.items if i["workItemId"] == workItemId), None)

    def dev_center_list_comments(self, workItemId):
        number = self.number(workItemId)
        return None if number is None else {"comments": self.comments.get(number, [])}

    def dev_center_list_work_item_ask_rounds(self, workItemId, state=None):
        return {"rounds": [r for r in self.rounds.get(self.number(workItemId), []) if state in (None, r["state"])]}

    def dev_center_list_mention_candidates(self, workItemId, q, limit=8):
        return {"items": [p for p in self.people if q in (p["email"] or "").lower()][:limit]}


class FakeKeychain:
    """Stands in for the functions of pm/config.py that ask the Keychain."""

    def __init__(self, test, log):
        self.entries, self.log, self.full = {}, log, lambda value: False
        for name in ("secret", "save_secret", "has_secret"):
            patcher = mock.patch.object(config, name, getattr(self, name))
            patcher.start()
            test.addCleanup(patcher.stop)

    def has_secret(self, customer, name):
        return "agent-office-%s-%s" % (customer, name) in self.entries

    def secret(self, customer, name):
        return self.entries["agent-office-%s-%s" % (customer, name)]

    def save_secret(self, customer, name, value):
        if self.full(value):
            raise config.ConfigError("cannot save agent-office-%s-%s in the Keychain" % (customer, name))
        self.log.append("saved %(refresh_token)s" % json.loads(value) + " True" * json.loads(value).get("sent", False))
        self.entries["agent-office-%s-%s" % (customer, name)] = value


class CenterTest(CustomerTest):
    def setUp(self):
        super().setUp()
        self.center = FakeCenter(self)
        self.keys = FakeKeychain(self, self.center.log)
        patcher = mock.patch.object(devcenter_client, "PAUSE", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings()
        self.signed_in()
        self.now = NOW

    def settings(self, me=ME, **more):
        return self.customer(me={"devcenter": me} if me else {}, sources={"devcenter": {"url": self.center.url, **more}})

    def signed_in(self, refresh="refresh-0", **more):
        self.center.refresh = refresh
        self.keys.entries[KEEP] = json.dumps({"client_id": "client-1", "refresh_token": refresh, "site": self.center.url, **more})

    def ask(self, customer, payload, budget):
        self.payloads.append(payload)
        return {"records": [{"record": m["record"], "part": "nothing"} for m in payload["new"]]}, 0.01

    def check(self, later=0, ask=None):
        """One run. Returns its result; `error` of the source is in self.error."""
        self.now += later
        self.payloads = []
        del self.center.calls[:]
        result = run.run("acme", self.base, self.now, ask=ask or self.ask)
        self.assertEqual(result["error"], "")
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            self.error = s.sources()["devcenter"]["error"]
            self.position = json.loads(s.sources()["devcenter"]["position"] or "{}")
        self.assertLessEqual({tool for tool, _ in self.center.calls}, ALLOWED)
        return result

    def listed(self, part=None):
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            return [i["summary"] if part else (i["part"], i["group"], i["summary"]) for i in s.items(math.inf)
                    if i["state"] != "closed" and part in (None, i["part"])]

    def test_only_reading_tools_with_known_arguments_get_out(self):
        session = devcenter_client.renew(config.load("acme", self.base))
        good = {"name": "dev_center_list_comments", "arguments": {"workItemId": "x"}}
        for bad in ({"name": "dev_center_create_comment"}, {"name": "dev_center_delete_work_item"}, {"name": ["dev_center_list_comments"]},
                    {"name": "dev_center_list_comments "}, {"arguments": {"workItemId": "x", "createdBy": ME}}, {"arguments": None}):
            params = {**good, **bad}
            for send in (lambda: session.call(params["name"], params["arguments"]), lambda: session._send(params)):
                with self.assertRaisesRegex(http.SourceError, "may not use this tool"):
                    send()
        self.assertEqual(self.center.calls, [])
        self.assertEqual(set(devcenter_client.TOOLS), ALLOWED)
        # no other code has the token, or sends a tool call of its own
        root = Path(config.__file__).resolve().parent.parent
        code = {str(p.relative_to(root)): p.read_text(encoding="utf-8")
                for p in [*root.glob("*.py"), *root.glob("pm/**/*.py"), *root.glob("*.js"), *root.glob("ui/*.js")]}
        for word, files in (("access_token", {"pm/devcenter.py"}), ("tools/call", {"pm/devcenter.py", "pm/http.py"}),
                            ("refresh_token", {"pm/devcenter.py"}), ("_access", {"pm/devcenter.py"}), ('"Bearer "', {"pm/devcenter.py", "pm/sources/azure.py", "pm/sources/github.py"})):
            self.assertEqual({name for name, text in code.items() if word in text}, files, word)
        # nor reads the sign-in: only sources with a key of their own call config.secret, each with a fixed name
        read = {(name, found) for name, text in code.items() for found in re.findall(r"(?<!has_)(?<!save_)(?<!def )\bsecret\((.*?)\)", text)}
        self.assertEqual(read, {("pm/sources/github.py", 'customer["id"], config.SECRETS["github"]'),
                                ("pm/config.py", "customer, name"), ("pm/devcenter.py", 'customer["id"], SECRET'),
                                *(("pm/sources/%s.py" % name, 'customer["id"], config.SECRETS["%s"]' % name) for name in ("jira", "gitlab", "slack"))})

    def test_calls_are_spread_out(self):
        session, waits, clock = devcenter_client.renew(config.load("acme", self.base)), [], [100.0]
        with mock.patch.object(devcenter_client, "PAUSE", 0.5), mock.patch.object(devcenter_client, "time") as fake:
            fake.monotonic = lambda: clock[0]
            fake.sleep = waits.append
            for passed in (0, 0.2, 9):
                clock[0] += passed
                session.call("dev_center_list_work_items", {"limit": 1})
        self.assertEqual([round(w, 3) for w in waits], [0, 0.3, 0])

    def test_discovery_stays_on_the_host(self):
        at = self.center.url
        for part, change in (("resource", {"resource": "https://elsewhere.example/api/mcp"}), ("resource", {"authorization_servers": ["https://elsewhere.example"]}),
                             ("server", {"issuer": "https://elsewhere.example"}), ("server", {"token_endpoint": "https://elsewhere.example/token"}),
                             ("server", {"token_endpoint": at.replace("http", "https") + "/token"}), ("server", {"token_endpoint": at + "@elsewhere.example/x"}),
                             ("server", {"authorization_endpoint": "//elsewhere.example/x"}), ("server", {"registration_endpoint": at + "0/x"}),
                             ("server", {"token_endpoint": at + "/token?to=x"}), ("server", {"code_challenge_methods_supported": ["plain"]})):
            self.center.moved = {part: change}
            self.check()
            self.assertRegex(self.error, "^Dev Center (gave an address on another site|does not offer the safe way)", change)
        self.assertEqual([line for line in self.center.log if not line.startswith("GET /.well-known/")], [])
        for url in ("http://devcenter.example", "https://devcenter.example/path", "ftp://127.0.0.1"):
            self.settings(url=url)
            self.check()
            self.assertRegex(self.error, "^Dev Center (has an address that is not allowed|needs sources.devcenter.url)", url)

    def test_new_token_is_saved_before_the_first_call(self):
        self.center.items = [work()]
        for n in range(1, 3):
            del self.center.log[:]
            self.check()
            self.assertEqual(self.error, "")
            log = [line for line in self.center.log if not line.startswith("GET")]
            self.assertEqual(log[:3], ["saved refresh-%d True" % (n - 1), "token refresh_token", "saved refresh-%d" % n])
            self.assertEqual({line for line in log[3:]} - ALLOWED, set())
        self.assertEqual(self.center.form, {"grant_type": "refresh_token", "refresh_token": "refresh-1", "client_id": "client-1",
                                            "resource": self.center.url + "/api/mcp"})
        self.assertEqual(set(self.center.agents), {"agent-office"})

    def test_renewal_that_fails(self):
        """What the run says, and whether the next one may send the same token again."""
        again = "needs a new sign-in: run python3 server.py sign-in acme devcenter"
        for answer, said, retry in (((500, {"error": "server_error"}), r"answered with an error \(500\)", True),
                                    ((503, {}), r"answered with an error \(503\)", True), ((403, "blocked"), r"refused access \(403\)", True),
                                    ((400, {"error": "invalid_grant"}), "^Dev Center " + again, False),
                                    ("nothing", "no usable answer.* It " + again, False), ((502, {}), "no usable answer.* It " + again, False),
                                    ((200, {"access_token": "a"}), "no usable answer.* It " + again, False), ((200, "{"), again, False)):
            self.signed_in()
            del self.center.spent[:]
            self.center.token_answer = answer
            del self.center.log[:]
            self.check()
            self.assertRegex(self.error, said, answer)
            self.center.token_answer = None
            self.check()
            self.assertEqual(self.center.log.count("token refresh_token"), 2 if retry else 1, answer)
            self.assertRegex(self.error, "^$" if retry else again, answer)
        # what cannot be reached was not sent anything
        self.signed_in(site="http://127.0.0.1:1")
        self.settings(url="http://127.0.0.1:1")
        self.check()
        self.assertEqual(self.error, "Dev Center could not be reached")
        self.assertNotIn("sent", json.loads(self.keys.entries[KEEP]))
        self.signed_in()
        self.settings()
        self.check()
        self.assertEqual(self.error, "")

    def test_keychain_that_cannot_save(self):
        self.keys.full = lambda value: True
        self.check()
        self.assertEqual((self.error, self.center.spent), ("cannot save %s in the Keychain" % KEEP, []))        # nothing is lost
        self.keys.full = lambda value: "refresh-1" in value
        self.check()
        self.assertRegex(self.error, "^Dev Center renewed the sign-in, but .*cannot save.*the old one is spent. It needs a new sign-in: run ")
        self.keys.full = lambda value: False
        self.check()
        self.assertRegex(self.error, "^Dev Center needs a new sign-in")
        self.assertEqual((self.center.spent, self.center.calls), (["refresh-0"], []))

    def test_a_sign_in_is_for_one_site(self):
        """Another address in customer.json gets nothing, not even a question where it signs people in."""
        other = FakeCenter(self)
        kept = json.loads(self.keys.entries[KEEP])
        for site in (self.center.url, None):
            self.keys.entries[KEEP] = entry = json.dumps({k: v for k, v in {**kept, "site": site}.items() if v})
            self.customer(me={"devcenter": ME}, sources={"devcenter": {"url": other.url}})
            self.check()
            self.assertRegex(self.error, "^Dev Center needs a new sign-in: run ")
            self.assertEqual((other.log, self.center.log, self.keys.entries[KEEP]), ([], [], entry))
        self.settings(url=self.center.url + "/")        # the same site
        self.signed_in()
        self.check()
        self.assertEqual(self.error, "")

    def test_no_sign_in_or_no_id(self):
        del self.keys.entries[KEEP]
        self.check()
        self.assertEqual(self.error, "Dev Center is not signed in: run python3 server.py sign-in acme devcenter in the folder of the office")
        self.keys.entries[KEEP] = "no json, but refresh-9"
        self.check()
        self.assertRegex(self.error, "^Dev Center needs a new sign-in: run ")
        self.signed_in()
        self.settings(me=None)
        self.check()
        self.assertEqual((self.error, self.center.log), ("Dev Center needs me.devcenter in customer.json", []))
        self.settings(me=BEN)
        self.center.items = [work()]
        self.center.tool_answer = lambda tool, arguments: None
        self.check()
        self.assertRegex(self.error, "does not know me.devcenter of customer.json")

    def test_two_runs_at_once_renew_once(self):
        seen, real = [], FakeCenter.dev_center_list_work_items

        def busy(**arguments):
            if not seen:
                seen.append(None)
                seen[0] = run.run("acme", self.base, NOW)["error"]
                with self.assertRaisesRegex(http.SourceError, "is going on"):
                    signin.sign_in("acme", self.base, None, ask=lambda text: "", say=lambda text: None)
            return real(self.center, **arguments)
        self.center.dev_center_list_work_items = busy
        self.check()
        self.assertEqual((seen, self.error, self.center.spent), (["already running"], "", ["refresh-0"]))

    def test_answers_that_are_no_data(self):
        self.center.items, self.center.comments = [work()], {1: [remark("c1")]}
        self.center.events = False                      # one JSON message instead of an event stream
        self.check()
        self.assertEqual((self.error, len(self.payloads)), ("", 1))
        before = self.position
        for answer, said in (((403, "<html>"), "refused access (403)"), ((429, {}), "is limiting requests (429)"),
                             ((401, {}), "ended the sign-in during the check (401)"),
                             ({"isError": True, "content": [{"type": "text", "text": "The operation failed. " + ANNA}]}, "gave an error"),
                             ({"isError": True, "structuredContent": {"status": 403, "error": "Forbidden"}},
                              "does not let this sign-in read it: ask who manages it for access")):
            self.center.tool_answer = lambda tool, arguments: answer if tool == "dev_center_list_comments" else None
            self.check(60)
            self.assertEqual((self.error, self.position), ("Dev Center " + said, before))
            self.assertEqual(self.center.calls[-1][0], "dev_center_list_comments")          # it stops there
        for deep in ("[" * 200000, '{"a":' * 200000):
            session = devcenter_client.Session(None, "")
            with mock.patch.object(session, "_send", lambda params: {"result": {"content": [{"text": deep}]}}):
                with self.assertRaisesRegex(http.SourceError, "cannot be read"):
                    session.call("dev_center_list_comments", {"workItemId": "x"})
        # an item that was archived while the run went on stops nothing
        self.center.tool_answer = lambda tool, arguments: {"isError": True, "structuredContent": {"error": "Work item not found"}} \
            if tool == "dev_center_list_comments" else None
        self.check(60)
        self.assertEqual(self.error, "")

    def test_groups_news_and_what_left(self):
        self.center.items = [work(1, "in-progress"), work(2, "testing", BEN, ME), work(3), work(4, "backlog", BEN, None, ME),
                             work(5, "backlog", BEN), work(6, "done")]
        self.check()
        first = [("to_do", "in_progress", "#1: Title 1"), ("to_do", "in_progress", "#2: Title 2"), ("to_do", "assigned", "#3: Title 3"),
                 ("to_do", "created", "#4: Title 4")]
        self.assertEqual(sorted(self.listed()), sorted(first))
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            record = s.record("devcenter", "#2")
        self.assertEqual((record["link"], record["text"], record["author"]), (self.center.url + "/admin/dev-center/items/2", "Title 2", "Anna Smith"))
        # archived, finished, given to someone else, moved on, and a new one
        self.center.items = [work(2, "done", BEN, ME), work(3, "backlog", BEN), work(4, "testing", BEN, None, ME, updated=NOW), work(7)]
        self.check(DAY)
        self.assertEqual(sorted(self.listed()), sorted([("to_do", "created", "#4: Title 4"), ("news", "", "#4: status backlog -> testing. Title 4"),
                                                        ("to_do", "assigned", "#7: Title 7"), ("news", "", "#7 is new: Title 7")]))
        asked = [arguments["ids"] for _, arguments in self.center.calls if "ids" in arguments]
        self.assertEqual([sorted(ids) for ids in asked], [[work(n)["workItemId"] for n in (1, 2, 3)]])
        self.assertEqual(self.position["his"], ["%d/%s" % (n, work(n)["workItemId"]) for n in (7, 4)])

    def act(self, summary, what="done"):
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            s.act(next(i["id"] for i in s.items(math.inf) if i["summary"] == summary), what)

    def test_an_item_that_becomes_mine(self):
        """Its comments of the last 14 days are read then, however often the others were read before."""
        said = lambda: sorted(m["text"] for p in self.payloads for m in p["new"])
        others = [work(1, assigned=BEN), work(2, "done"), work(3, assigned=BEN), work(4, assigned=BEN)]
        self.center.items = [work(9), *others]
        self.center.comments = {n: [remark("old%d" % n, body="too old", ts=NOW - 20 * DAY), remark("c%d" % n, body="for %d" % n, ts=NOW - 3 * DAY)] for n in (1, 2, 3)}
        self.check()
        self.assertEqual(said(), [])
        # assigned, opened again, and as tester: each written long before this run
        self.center.items = [work(9), work(1), work(2), work(3, "testing", BEN, ME), others[3]]
        self.check(2 * DAY)
        self.assertEqual(said(), ["for 1", "for 2", "for 3"])
        self.assertEqual(sorted(self.listed("to_do")), ["#%d: Title %d" % (n, n) for n in (1, 2, 3, 9)])
        # done here stays done while it stays mine
        self.act("#1: Title 1")
        for _ in range(2):
            self.check(DAY)
            self.assertEqual((said(), len(self.listed("to_do"))), ([], 3))
        # Ben has it for a while, and then I have it again
        self.center.items[1] = work(1, assigned=BEN)
        self.center.comments[1].append(remark("c1b", body="yours again", ts=self.now + DAY))
        self.check(DAY)
        self.check(DAY)
        self.assertEqual((said(), len(self.listed("to_do"))), ([], 3))
        self.center.items[1] = work(1)
        self.check(DAY)
        self.assertEqual((said(), "#1: Title 1" in self.listed("to_do")), (["yours again"], True))
        # a run that is cut off finds what I created later, with what was said meanwhile
        (self.base / "acme" / "pm.db").unlink()
        self.center.items = [work(n, assigned=BEN, updated=NOW - n) for n in range(10, 210)] + [work(300, "backlog", BEN, None, ME, updated=NOW - 3 * DAY)]
        self.center.comments = {300: [remark("c300", body="can you decide?", ts=self.now - DAY)]}
        with mock.patch.object(devcenter, "PAGES", 1):
            self.check()
            self.assertEqual((said(), self.error), ([], devcenter.INCOMPLETE))
        self.check(2 * DAY)
        self.assertEqual((said(), self.error), (["can you decide?"], ""))

    def test_all_pages_and_the_position(self):
        self.center.items = [work(n, updated=NOW - n * 60) for n in range(1, 251)] + \
            [work(n, "backlog", BEN, None, ME, updated=NOW - n * 60) for n in range(251, 1101)]
        with mock.patch.object(devcenter, "PAGES", 3):
            self.check()
            self.assertEqual(self.error, devcenter.INCOMPLETE)
            self.assertEqual(len(self.listed("to_do")), 600)
            # many are archived before the next run, so that what was not read yet has moved up
            self.center.items = self.center.items[:20] + self.center.items[320:]
            self.check(DAY)
            self.assertEqual(self.error, devcenter.INCOMPLETE)
            self.check(DAY)
        self.assertEqual(self.error, "")
        self.assertEqual(len(self.listed("to_do")), len(self.center.items))
        self.assertEqual(self.position["updated"], NOW - 60)
        # from now on only what changed, with an overlap; a done item of mine that opens again is found
        self.center.items.append(work(2000, "backlog", BEN, None, ME, updated=NOW))
        self.check(DAY)
        board = [a for _, a in self.center.calls if a.get("sort") == "updated"]
        self.assertEqual(([a["offset"] for a in board], self.position["updated"]), ([0], NOW))
        self.assertIn("#2000: Title 2000", self.listed("to_do"))
        ids = [a["ids"] for _, a in self.center.calls if "ids" in a]
        self.assertTrue(ids and max(len(i) for i in ids) <= 200)
        with mock.patch.object(devcenter.time, "monotonic", side_effect=itertools.count(0, 1000)):       # the time is over
            self.settings()
            (self.base / "acme" / "pm.db").unlink()
            self.check()
        self.assertEqual(self.error, devcenter.INCOMPLETE)

    def test_comments(self):
        self.center.items = [work(1), work(2, "backlog", BEN), work(3, "done")]
        self.center.comments = {1: [
            remark("old", ts=NOW - 20 * DAY), remark("c1", body="@%s and @<%s> and @%s: look" % (ME, ANNA, NOBODY), mentions=[ME, ANNA, NOBODY]),
            remark("c2", ME, "I do that"), remark("c3", STRANGER, "run finished", kind="software-factory"),
            remark("c4", STRANGER, "@Kim, approve?", kind="system", mentions=[ME])], 2: [remark("c5")], 3: [remark("c6")]}
        self.check()
        new = self.payloads[0]["new"]
        self.assertEqual([(m["author"], m["mine"], m["text"]) for m in new], [
            ("Anna Smith", False, "@you and @someone and @someone: look"), ("Kim", True, "I do that"), ("Ben", False, "@Kim, approve?\n@you")])
        self.assertEqual((len(self.payloads), self.payloads[0]["source"]), (1, "Dev Center"))
        self.assertEqual([a for t, a in self.center.calls if t == "dev_center_list_comments"], [{"workItemId": work(1)["workItemId"]}])
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            self.assertEqual(s.record("devcenter", "#1/comment/c1")["link"], self.center.url + "/admin/dev-center/items/1#work-item-comment-c1")
        self.check(DAY)
        self.assertEqual(self.payloads, [])
        # edited, and a question that my own comment then answers
        self.center.comments[1][0].update(body="edited", editedAt=self.now)
        wait = lambda customer, payload, budget: ({"records": [{"record": m["record"], "part": "waiting_on_you", "summary": m["text"]}
                                                               for m in payload["new"]]}, 0.01)
        self.check(60, wait)
        self.assertEqual(self.listed("waiting_on_you"), ["edited"])
        self.center.comments[1].append(remark("c7", ME, "done", ts=self.now + 30))
        self.check(60)
        self.assertEqual(self.listed("waiting_on_you"), [])

    def test_what_waits_on_me(self):
        off = lambda state, acts=False, why=None: {"state": state, "why": why, "viewerActs": acts}
        self.center.items = [work(1, handOff=off("decision", True)), work(2, "backlog", BEN, None, ME, handOff=off("decision")),
                             work(3, handOff=off("manual", True, "Ask\nthe bank")), work(4, handOff=off("blocked")),
                             work(5, "backlog", None, handOff=off("missing-access", True), updated=NOW - 90 * DAY), work(6, "backlog", BEN, handOff=off("decision")),
                             work(7, "backlog", None, handOff=off("manual", True, "Ask\nthe bank")), work(8, handOff=off("failed", True))]
        self.center.areas = [5, 6, 7]
        self.center.rounds = {1: [ask_round(1, "Old?", state="answered"), ask_round(2, "Which colour?", "Which size?")], 2: [ask_round(3, "Go on?")]}
        self.check()
        self.assertEqual(sorted(self.listed("waiting_on_you")), [
            "#1: Which colour? (and 1 more) (Title 1)", "#2: Go on? (Title 2)", "#5: this needs access that you may have (Title 5)",
            "#7: Ask (Title 7)", "#8: a check failed (Title 8)"])
        self.assertIn("#3: Title 3", self.listed("to_do"))      # only that a person has to do it: that is what To do is
        self.assertEqual([a for t, a in self.center.calls if t.endswith("ask_rounds")],
                         [{"workItemId": work(n)["workItemId"], "state": "open"} for n in (1, 2)])
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            asked = next(i for i in s.items(math.inf) if i["summary"].startswith("#2: Go"))
            self.assertEqual((asked["draft"], asked["link"]), ("", self.center.url + "/admin/dev-center/items/2"))
            self.assertEqual(s.messages(asked["id"])[0]["text"], "Go on?\nBody of Go on?\n- Red\n- Blue")
            s.act(asked["id"], "done")
        # a comment of mine is no answer; what I marked as done stays away while the question is the same
        self.center.comments = {1: [remark("c1", ME, "hm", ts=NOW + 60)]}
        self.check(DAY)
        self.assertEqual(len(self.listed("waiting_on_you")), 4)
        # answered, or no longer waiting on me
        self.center.rounds = {1: [ask_round(2, "Which colour?", state="answered")], 2: [ask_round(3, "Go on?", state="answered")]}
        for n in (4, 6, 7):
            self.center.items[n]["handOff"] = None
        self.check(DAY)
        self.assertEqual(self.listed("waiting_on_you"), [])
        # the same words in a new round are asked again
        self.center.rounds = {1: [ask_round(4, "Which colour?")], 2: [ask_round(5, "Go on?")]}
        self.check(DAY)
        self.assertEqual(sorted(self.listed("waiting_on_you")), ["#1: Which colour? (Title 1)", "#2: Go on? (Title 2)"])
        self.center.items[0]["status"] = "done"
        self.check(DAY)
        self.assertEqual(self.listed("waiting_on_you"), ["#2: Go on? (Title 2)"])

    def test_who_acts_could_not_be_worked_out(self):
        """The service then answers without saying so. That closes nothing, and brings back nothing that I finished."""
        off = lambda state, why=None: {"state": state, "why": why, "viewerActs": True}
        access = lambda n, who=ME: work(n, assigned=who, handOff=off("missing-access", "Key %d" % n), triageState="ready-for-human")
        self.center.items = [access(1), access(2), access(3, None), work(4, handOff=off("decision")), work(5)]
        self.center.areas, self.center.rounds = [3], {4: [ask_round()]}
        self.check()
        waits = ["#1: Key 1 (Title 1)", "#3: Key 3 (Title 3)", "#4: Which colour? (Title 4)"]
        self.act("#2: Key 2 (Title 2)")
        self.assertEqual(sorted(self.listed("waiting_on_you")), waits)
        for how in ("missing", "null"):
            self.center.blind = lambda asked: how
            for _ in range(2):
                self.check(DAY)
                self.assertEqual((sorted(self.listed("waiting_on_you")), self.error), (waits, devcenter.UNSURE), how)
            self.center.blind = lambda asked: ""
            self.check(DAY)
            self.assertEqual((sorted(self.listed("waiting_on_you")), self.error), (waits, ""), how)
        # one answer of the run is enough to know
        self.center.blind = lambda asked: "null" if asked["mine"] else ""
        self.check(DAY)
        self.assertEqual((sorted(self.listed("waiting_on_you")), self.error), (waits, ""))
        # nothing in the answer shows it: what waited is asked once more before it is believed
        self.center.blind = lambda asked: ""
        self.center.items = [self.center.items[3], work(5)]
        self.check(DAY)
        self.assertEqual(self.listed("waiting_on_you"), waits[2:])
        self.center.blind = lambda asked: "" if asked["ids"] else "null"
        self.check(DAY)
        self.assertEqual((self.listed("waiting_on_you"), self.error), (waits[2:], ""))
        # one that is only followed as well: I created it, Ben has it, and it did not change
        question = {**self.center.items[0], "assignedToPersonGuid": BEN, "createdBy": ME, "updatedAt": NOW - 5 * DAY}
        self.center.items = [question, work(5, updated=self.now), work(6, assigned=BEN, updated=NOW - 4 * DAY)]
        self.check(DAY)
        followed = []
        self.center.blind = lambda asked: "null" if asked["ids"] and not followed.append(1) and len(followed) == 1 else ""
        with mock.patch.object(devcenter, "PAGE", 1):           # the board is read as far as #6
            self.check(DAY)
        self.assertEqual((self.listed("waiting_on_you"), self.error, len(followed)), (waits[2:], "", 2))
        # any answer that shows the failure is enough, also when the one about this item does not
        self.center.items = [question, work(5, kind="task", handOff=off("manual"))]
        self.center.blind = lambda asked: ""
        self.check(DAY)
        for finished in (False, True):
            if finished:
                self.act(waits[2])
            self.center.blind = lambda asked: "null"
            self.check(DAY)
            self.assertEqual((self.listed("waiting_on_you"), self.error), ([] if finished else waits[2:], devcenter.UNSURE))
            self.center.blind = lambda asked: ""
            self.check(DAY)
            self.assertEqual((self.listed("waiting_on_you"), self.error), ([] if finished else waits[2:], ""))
        self.center.rounds = {4: [ask_round(2)]}
        self.check(DAY)
        self.assertEqual(self.listed("waiting_on_you"), waits[2:])
        question["handOff"] = None
        self.check(DAY)
        self.assertEqual((self.listed("waiting_on_you"), self.error), ([], ""))

    def browser(self, change=None, more=()):
        """Approves: goes where the start page leads and comes back with an answer. change: of the answer."""
        def get(url):
            c = client.HTTPConnection(urllib.parse.urlsplit(url).netloc, timeout=5)
            self.addCleanup(c.close)
            c.request("GET", url.split(c.host + ":%d" % c.port, 1)[1])
            answer = c.getresponse()
            self.pages.append((answer.status, answer.read().decode()))
            return answer

        def browse(start):
            self.start, self.pages = start, []
            leads = get(start).headers["Location"]
            self.assertIsNone(get(start).headers["Location"])           # it leads there once
            self.asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(leads).query))
            self.assertTrue(leads.startswith(self.center.url + "/api/mcp/oauth/authorize?"))
            self.center.challenge = self.asked["code_challenge"]
            back = lambda **q: get(self.asked["redirect_uri"] + "?" + urllib.parse.urlencode(q, doseq=True))
            for query in more:
                back(**query)
            back(**{"code": "code-1", "state": self.asked["state"], "iss": "x", **(change or {})})
        return browse

    def sign_in(self, browse, email="kim@acme.example", **more):
        said, asked = [], []
        answers = iter(["", email])
        try:
            signin.sign_in("acme", self.base, server.write_config, ask=lambda text: (asked.append(text), next(answers))[1], say=said.append,
                           browse=browse, **{"wait": 5, **more})         # a check that fails in browse is not seen: then this ends it
            wrong = ""
        except (http.SourceError, config.ConfigError) as e:
            wrong = str(e)
            said.append("".join(traceback.format_exception(type(e), e, e.__traceback__)))
        shown = "\n".join(said + asked)
        for secret in ("code-1", "refresh-", "access-", self.asked["state"], self.asked["code_challenge"]):
            self.assertNotIn(secret, shown)
        self.said = shown
        return wrong

    def test_sign_in(self):
        self.settings(me=None)
        self.center.people = [{"personGuid": BEN, "email": "not-kim@acme.example"}, {"personGuid": ME, "email": "Kim@acme.example"},
                              {"personGuid": ANNA, "email": None}]
        self.center.items = [work()]
        del self.keys.entries[KEEP]
        self.assertEqual(self.sign_in(self.browser()), "")
        self.assertEqual({k: self.asked[k] for k in ("client_id", "response_type", "scope", "resource", "code_challenge_method")},
                         {"client_id": "client-1", "response_type": "code", "scope": "dev-center", "resource": self.center.url + "/api/mcp",
                          "code_challenge_method": "S256"})
        self.assertRegex(self.asked["redirect_uri"], r"^http://127\.0\.0\.1:\d+/callback$")
        self.assertEqual((self.center.registered["client_name"], self.center.registered["redirect_uris"]),
                         ("Agent Office (reads only)", ["http://127.0.0.1/callback"]))
        self.assertEqual(json.loads(self.keys.entries[KEEP]), {"client_id": "client-1", "refresh_token": "refresh-1", "site": self.center.url})
        log = [line for line in self.center.log if not line.startswith("GET")]
        self.assertEqual(log[:3], ["register", "token authorization_code", "saved refresh-1"])
        self.assertEqual(json.loads((self.base / "acme" / "customer.json").read_text())["me"], {"devcenter": ME})
        self.assertLessEqual({tool for tool, _ in self.center.calls}, ALLOWED)
        for words in ("writing and deleting", "only to read", "Connected assistants", "MCP Connect", self.start):
            self.assertIn(words, self.said)
        status, page = self.pages[-1]
        self.assertEqual((status, "You can close this page" in page, "code-1" in page, self.asked["state"] in page), (200, True, False, False))
        with self.assertRaises(OSError):                # nobody listens any more
            client.HTTPConnection(urllib.parse.urlsplit(self.start).netloc, timeout=5).request("GET", "/")
        self.check()
        self.assertEqual((self.error, self.listed("to_do")), ("", ["#1: Title 1"]))

    def test_sign_in_without_his_id(self):
        self.settings(me=None)
        self.center.items = [work()]
        self.center.people = [{"personGuid": BEN, "email": "not-kim@acme.example"}]
        for email in ("kim@acme.example", ""):
            self.assertEqual(self.sign_in(self.browser(), email), "")
            self.assertIn('"me": { "devcenter": "<', self.said)
            self.assertIn("refresh-", self.keys.entries[KEEP])
            self.assertEqual(json.loads((self.base / "acme" / "customer.json").read_text())["me"], {})
        # the search fails, or gives something that is no id
        for answer, people in (((500, {}), []), (None, [{"personGuid": "\x1b]0;x\x07 text", "email": "kim@acme.example"}])):
            self.center.tool_answer, self.center.people = lambda tool, arguments: answer, people
            self.assertEqual(self.sign_in(self.browser()), "")
            self.assertIn('"me": { "devcenter": "<', self.said)
            self.assertEqual(json.loads((self.base / "acme" / "customer.json").read_text())["me"], {})
        # signed in as someone else: the id goes along, and that is said; nobody found leaves it
        self.center.people = [{"personGuid": ME, "email": "kim@acme.example"}]
        self.settings(me=BEN)
        for email, me, said in (("no@acme.example", BEN, "still has the id"), ("kim@acme.example", ME, "another id"), ("kim@acme.example", ME, "already")):
            self.assertEqual(self.sign_in(self.browser(), email), "")
            self.assertEqual(json.loads((self.base / "acme" / "customer.json").read_text())["me"], {"devcenter": me})
            self.assertIn(said, self.said)

    def test_answers_that_end_or_do_not_end_the_sign_in(self):
        kept = self.keys.entries[KEEP]
        for change, wrong in (({"code": []}, "sent an answer without a code"), ({"code": ["code-1", "code-2"]}, "sent an answer without a code"),
                              ({"code": "a b"}, "sent an answer without a code"), ({"error": "access_denied"}, "was not approved"),
                              ({"state": "wrong"}, "got no approval in time"), ({"state": []}, "got no approval in time"),
                              ({"state": "\u00e9"}, "got no approval in time")):
            told = self.sign_in(self.browser(change), wait=0.2)
            self.assertIn("Dev Center " + wrong, told, change)
            self.assertEqual("MCP Connect" in told, wrong != "sent an answer without a code", change)
            self.assertEqual((self.keys.entries[KEEP], self.center.count), (kept, 0), change)
        # a stranger's answer before the right one changes nothing, and the second one neither
        self.assertEqual(self.sign_in(self.browser(more=[{"code": "code-9", "state": "wrong"}])), "")
        self.assertEqual([status for status, _ in self.pages], [302, 400, 400, 200])
        listener = signin._Listener("the-state")
        self.addCleanup(listener.close)
        self.assertEqual([listener.take("state=the-state&code=" + code) for code in ("one", "two")], [True, False])
        self.assertEqual(listener.code, "one")
        self.center.token_answer = (400, {"error": "invalid_grant", "error_description": "code-1"})
        self.assertRegex(self.sign_in(self.browser()), "^Dev Center answered with an error.* withdraw it .*Connected assistants")
        self.center.token_answer = (200, {"access_token": "a"})
        self.assertRegex(self.sign_in(self.browser()), "^Dev Center sent an answer that cannot be read.* withdraw it .*Connected assistants")
        self.center.token_answer = None
        self.keys.full = lambda value: True
        self.assertRegex(self.sign_in(self.browser()), "^cannot save %s in the Keychain.* withdraw it .*Connected assistants" % KEEP)

    def test_another_process_can_write_customer_json_at_the_same_time(self):
        """The sign-in runs beside the office: what both change is kept."""
        path = self.settings() / "customer.json"
        code = "import sys; sys.path.insert(0, sys.argv[1]); import server, pathlib\nfor n in range(60): " \
               "server.write_config(pathlib.Path(sys.argv[2]), lambda data: data.setdefault(sys.argv[3], []).append(n))"
        root = str(Path(server.__file__).resolve().parent)
        both = [subprocess.Popen([sys.executable, "-c", code, root, str(path), name]) for name in ("one", "two")]
        self.assertEqual([p.wait(60) for p in both], [0, 0])
        data = json.loads(path.read_text())
        self.assertEqual((data["one"], data["two"], data["me"]), (list(range(60)), list(range(60)), {"devcenter": ME}))
        # one that keeps the lock holds nobody up for long
        change = lambda data: data.update(more=data.get("more", 0) + 1)
        held = os.open(str(path.parent), os.O_RDONLY)
        try:
            fcntl.flock(held, fcntl.LOCK_EX)
            with mock.patch.object(server, "LOCK_WAIT", 0.2):
                ok, wrong = server.write_config(path, change)
        finally:
            os.close(held)
        self.assertEqual((ok, "could not be saved" in wrong, json.loads(path.read_text())), (False, True, data))
        # a folder that cannot be locked is no reason not to save; one that cannot be written is said
        with mock.patch.object(server.fcntl, "flock", side_effect=OSError(45, "not supported")):
            self.assertEqual(server.write_config(path, change), (True, ""))
        self.addCleanup(path.parent.chmod, 0o700)
        path.parent.chmod(0o300)
        self.assertEqual(server.write_config(path, change), (True, ""))
        path.parent.chmod(0o500)
        ok, wrong = server.write_config(path, change)
        self.assertEqual((ok, "could not be saved" in wrong, json.loads(path.read_text())["more"]), (False, True, 2))

    def test_no_secret_in_what_is_stored_or_shown(self):
        self.center.items, self.center.comments = [work()], {1: [remark("c1")]}
        shown = [json.dumps(self.check())]
        for answer in ((500, "refresh-1 access-1"), (400, "refresh-1")):
            self.center.token_answer = answer
            shown += [json.dumps(self.check()), self.error]
        with contextlib.closing(store.Store(config.load("acme", self.base))) as s:
            shown += s.db.iterdump()
        server.load_config(Path("/nonexistent/config.json"))        # defaults only, so no notifications
        state = server.State(self.base, data_dir=self.base / "data", state_dir=self.base / "state")
        state.pm_base, state.herdr = self.base, False
        shown += [json.dumps(state.get()), json.dumps(state.pm_followups("acme")), json.dumps(state.pm_settings("acme"))]
        for secret in ("refresh-", "access-", "client-1"):
            self.assertNotIn(secret, "\n".join(shown))
        self.assertNotIn(ME, "\n".join(shown[-3:]))


class FakeSlack:
    """A local MCP server that answers like Composio does for Slack, about made-up conversations."""

    def __init__(self, test, account="slack_acme"):
        fake, self.account = self, account
        self.messages, self.threads = [], {}        # what the search finds; (channel, ts) -> messages of a thread
        self.conversations = [{"id": "C1", "name": "webshop"}, {"id": "D1", "is_im": True, "user": "U2"},
                              {"id": "G1", "name": "mpdm-me--anna--ben-1", "is_mpim": True}]
        self.users = {"U1": "Kim", "U2": "Anna", "U3": "Ben", "UB": "Alerts", "UJ": "Jira"}
        self.bots = {"UB", "UJ"}
        self.fits = lambda tool, found: True        # whether an answer with these rows is given whole
        self.wrong = lambda tool, arguments: None   # an error text instead of the answer
        self.events, self.http_status, self.sessions = False, None, 0
        self.live, self.methods, self.calls, self.headers = set(), [], [], []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.methods.append(body["method"])
                fake.headers.append(dict(self.headers))
                if fake.http_status:
                    return self.reply(fake.http_status, "bad key " + TOKEN)
                if body["method"] == "initialize":
                    fake.sessions += 1
                    fake.live = {"s%d" % fake.sessions}
                    return self.reply(200, self.rpc(body, {"protocolVersion": "2025-06-18"}), {"Mcp-Session-Id": "s%d" % fake.sessions})
                if self.headers["Mcp-Session-Id"] not in fake.live:
                    return self.reply(404, "")
                if body["method"] != "tools/call":
                    return self.reply(202, "")
                call = body["params"]["arguments"]
                tool, = call["tools"]
                assert body["params"]["name"] == "COMPOSIO_MULTI_EXECUTE_TOOL" and call["sync_response_to_workbench"] is False
                fake.calls.append((tool["tool_slug"], tool["account"], tool["arguments"]))
                said = {"data": {"results": [{"response": fake.respond(*fake.calls[-1])}]}, "error": None}
                self.reply(200, self.rpc(body, {"content": [{"type": "text", "text": json.dumps(said, ensure_ascii=False)}]}))

            def rpc(self, body, result):
                return json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}, ensure_ascii=False)

            def reply(self, status, text, headers=()):
                kind = "application/json"
                if fake.events and text and status == 200:
                    other = json.dumps({"jsonrpc": "2.0", "method": "notifications/message"})
                    text, kind = "".join("event: message\r\ndata: %s\r\n\r\n" % t for t in (other, text)), "text/event-stream"
                data = text.encode()
                self.send_response(status)
                for name, value in {"Content-Type": kind, "Content-Length": str(len(data)), **dict(headers)}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        self.url = "http://127.0.0.1:%d" % server.server_address[1]

    def respond(self, tool, account, arguments):
        wrong = self.wrong(tool, arguments)
        if account != self.account:
            wrong = "no such account"
        if wrong:
            return {"successful": False, "error": wrong, "data": {}}
        rows, data = self.answer(tool, arguments)
        if rows is None:
            return {"successful": False, "error": data, "data": {}}
        if not self.fits(tool, rows):
            return {"successful": True, "error": None, "data_preview": data}
        return {"successful": True, "error": None, "data": data}

    def answer(self, tool, a):
        if tool == "SLACK_SEARCH_MESSAGES":
            day, *out = a["query"].split()
            out = [o[len("-in:#"):] for o in out]
            found = sorted((m for m in self.messages if "on:" + m["filed"] == day and m["channel"]["name"] not in out),
                           key=lambda m: float(m["ts"]))
            assert a["sort"] == "timestamp" and 1 <= a["page"] <= slack.PAGES       # there is no page after that
            if a["sort_dir"] == "desc":
                found.reverse()
            rows = found[(a["page"] - 1) * a["count"]:][:a["count"]]
            return rows, {"messages": {"total": len(found), "matches": [{k: v for k, v in m.items() if k != "filed"} for m in rows]}}
        if tool == "SLACK_LIST_CONVERSATIONS":
            found, name = [c for c in self.conversations if bool(c.get("is_im") or c.get("is_mpim")) == (a["types"] == "im,mpim")
                           and not (a["exclude_archived"] and c.get("is_archived"))], "channels"
        elif tool == "SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION":
            if (a["channel"], a["ts"]) not in self.threads:
                return None, "Slack said: thread_not_found"
            found, name = self.threads[a["channel"], a["ts"]], "messages"
        else:
            if a["user"] not in self.users:
                return None, "Slack said: user_not_found"
            return [a], {"user": {"id": a["user"], "name": "handle", "real_name": self.users[a["user"]], "is_bot": a["user"] in self.bots}}
        start = int(a.get("cursor") or 0)
        end = start + a["limit"]
        return found[start:end], {name: found[start:end], "response_metadata": {"next_cursor": str(end) if end < len(found) else ""}}

    def say(self, text, channel="C1", ts=None, user="U2", thread=None, filed=None, host="chat.acme.example", **more):
        """Someone writes something, by default one second after the last message. Returns its ts as Slack writes it."""
        ts = "%.6f" % (NOW - 3600 + len(self.messages) if ts is None else ts)
        assert (channel, ts) not in [(m["channel"]["id"], m["ts"]) for m in self.messages]
        link = "https://%s/archives/%s/p%s" % (host, channel, ts.replace(".", ""))
        names = {c["id"]: c.get("name") or c.get("user") for c in self.conversations}
        where = {"id": channel, "name": names.get(channel, "other-" + channel.lower()), "is_im": channel[0] == "D",
                 "is_mpim": channel[0] == "G"}
        self.messages.append({
            "channel": where, "ts": ts, "text": text, "user": user, "username": "handle",
            "permalink": link + ("?thread_ts=%s&cid=%s" % (thread, channel) if thread else ""),
            "filed": filed or slack_day(float(ts)), **more})
        return ts

    def used(self, tool):
        return [a for slug, _, a in self.calls if slug == tool]


def slack_day(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class SlackTest(CustomerTest):
    def setUp(self):
        super().setUp()
        self.fake = FakeSlack(self)
        self.slept = []
        for where, name, value in ((config, "secret", mock.Mock(return_value=TOKEN)), (http, "COMPOSIO", self.fake.url),
                                   (slack, "sleep", self.slept.append)):
            patcher = mock.patch.object(where, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def settings(self, **more):
        return {"me": {"slack": "U1"}, "sources": {"slack": {
            "account": "slack_acme", "workspace_url": "https://chat.acme.example/", **more}}}

    def collect(self, position=None, now=NOW, **more):
        """(records by text, position, meta). Without a position only the last days are read."""
        position = json.dumps({"from": now - 60 - DAY}) if position is None else position
        records, position, meta = slack.collect({"id": "acme", **self.settings(**more)}, position, now)
        self.assertEqual(len({r["key"] for r in records}), len(records))
        return {r["text"]: r for r in records}, position, meta

    def fails(self, wrong, **more):
        with self.assertRaisesRegex(http.SourceError, wrong) as caught:
            self.collect(**more)
        self.assertNotIn(TOKEN, str(caught.exception))
        return str(caught.exception)

    # --- the call

    def test_composio_refuses_tools_not_on_the_list(self):
        for tool in ("SLACK_SEND_MESSAGE", "SLACK_FETCH_CONVERSATION_HISTORY", "slack_search_messages", "", None, ["SLACK_SEARCH_MESSAGES"]):
            with self.assertRaises(http.SourceError, msg=tool):
                http.composio(tool, {}, "slack_acme", TOKEN)
        one = {"tool_slug": "SLACK_LIST_CONVERSATIONS", "account": "slack_acme", "arguments": {}}
        for tools in ([one, one], [one, {**one, "tool_slug": "SLACK_SEND_MESSAGE"}], []):      # and right before sending
            with self.assertRaises(http.SourceError):
                http._rpc("tools/call", {"name": http.EXECUTE, "arguments": {"tools": tools}}, TOKEN, None)
        with self.assertRaises(http.SourceError):
            http._rpc("tools/call", {"name": "COMPOSIO_REMOTE_BASH_TOOL", "arguments": {"tools": [one]}}, TOKEN, None)
        self.assertEqual(self.fake.methods, [])
        self.assertFalse([t for t in http.ALLOWED_TOOLS if not re.match("SLACK_(SEARCH|LIST|FETCH|RETRIEVE)_", t)])

    def test_composio_refuses_a_missing_account(self):
        for account in ("", " ", None):
            with self.assertRaisesRegex(http.SourceError, "account"):
                http.composio("SLACK_LIST_CONVERSATIONS", {}, account, TOKEN)
            self.fails("account", account=account)
        self.assertEqual(self.fake.methods, [])

    def test_composio_preview_is_never_data(self):
        self.fake.fits = lambda tool, rows: False
        with self.assertRaises(http.AnswerTooBig):
            http.composio("SLACK_RETRIEVE_DETAILED_USER_INFORMATION", {"user": "U1"}, "slack_acme", TOKEN)

    def test_composio_reads_json_and_events_in_one_session(self):
        words = "a\u2028b\x85c \u00e9"             # a line end to Python, not to an event stream
        self.fake.users["U2"] = words
        for self.fake.events in (False, True):
            got = http.composio("SLACK_RETRIEVE_DETAILED_USER_INFORMATION", {"user": "U2"}, "slack_acme", TOKEN)
            self.assertEqual(got["user"]["real_name"], words)
        self.assertEqual(self.fake.methods, ["initialize", "notifications/initialized", "tools/call", "tools/call"])
        self.fake.live = set()                      # the session ended: one new one
        http.composio("SLACK_RETRIEVE_DETAILED_USER_INFORMATION", {"user": "U2"}, "slack_acme", TOKEN)
        self.assertEqual(self.fake.sessions, 2)

    def test_composio_errors_hold_no_key_and_no_answer(self):
        self.fake.wrong = lambda tool, arguments: "it says: secret words " + TOKEN
        self.assertNotIn("secret words", self.fails("^Slack "))
        self.fake.wrong = lambda tool, arguments: "Slack said: missing_scope"
        self.fails("missing_scope")
        self.fake.http_status = 401
        self.assertEqual(self.fails("401"), "Slack is read through Composio, which refused the login (401)")
        self.assertTrue(all(h.get("X-Consumer-Api-Key", h.get("x-consumer-api-key")) == TOKEN for h in self.fake.headers))

    # --- reading a day

    def test_slack_halves_the_page_until_the_answer_is_complete(self):
        for n in range(45):
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)
        # around the 21st message only small pages fit, and the list of conversations has to be cut up as well
        self.fake.fits = lambda tool, rows: len(rows) <= (2 if any(r.get("text") in ("m20", "m25") for r in rows) else
                                                          1 if tool == "SLACK_LIST_CONVERSATIONS" else 16)
        self.assertEqual(set(self.collect()[0]), {"m%d" % n for n in range(45)})
        sizes = [a["count"] for a in self.fake.used("SLACK_SEARCH_MESSAGES")]
        self.assertTrue(2 in sizes and sizes[sizes.index(2):].count(16), sizes)         # and back to big ones

    def test_slack_message_too_big_is_named_and_skipped(self):
        for n in range(150):
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)
        everything = {"m%d" % n for n in range(150)}
        for big, lost, said in (({"m20"}, {"m20"}, "1 Slack message could not be read"),
                                ({"m0", "m149"}, {"m0", "m149"}, "2 Slack messages could not be read"),
                                # a page of one message after the hundredth does not exist, only from the other end
                                ({"m100"}, {"m100"}, "1 Slack message could not be read")):
            self.fake.fits = lambda tool, rows: not any(r.get("text") in big for r in rows)
            got, position, meta = self.collect()
            self.assertEqual((everything - set(got), meta["incomplete"]), (lost, said))
            self.assertEqual(json.loads(position)["from"], NOW - DAY)
        for n in range(150, 1000):      # further on not even half a page exists; the other end is read up to there
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)
        self.fake.fits = lambda tool, rows: not any(r.get("text") == "m10" for r in rows) \
            and len({r.get("text") for r in rows} & {"m900", "m903", "m905"}) < 2
        self.slow(1.5)
        for limit, lost, most in ((slack.LIMIT, 1, 95), (300, 17, 85)):         # and only when there is time for it
            del self.fake.calls[:]
            with mock.patch.object(slack, "LIMIT", limit):
                got, _, meta = self.collect()
            self.assertEqual((1000 - len(got), "incomplete" in meta), (lost, bool(lost)))
            self.assertLess(len(self.fake.used("SLACK_SEARCH_MESSAGES")), most)
        # not reached from both ends: once more, when there is a channel to leave out by now
        self.fake.messages.clear()
        for n in range(80):
            self.fake.say("m%d" % n, "C8" if n >= 72 else "C1", ts=NOW - 5000 + n)
        self.fake.fits = lambda tool, rows: len({r.get("text") for r in rows} & {"m39", "m40"}) < 2
        with mock.patch.object(slack, "PAGES", 4):
            got, _, meta = self.collect()
        self.assertEqual((len(got), meta.get("incomplete")), (72, None))
        old = "5.000001"                            # in a thread from before the first day
        self.fake.messages.clear()
        self.fake.say("and?", thread=old)
        self.fake.threads["C1", old] = [{"ts": old, "user": "U2", "text": "big"}]
        self.fake.fits = lambda tool, rows: not any(r.get("text") == "big" for r in rows)
        got, _, meta = self.collect()
        self.assertEqual((set(got), meta["incomplete"]), ({"and?"}, "At least 1 Slack message could not be read"))

    def test_slack_retries_a_timeout_once(self):
        real, sent = http._request, []

        def request(url, headers, body, parse, timeout):
            sent.append(json.loads(body)["method"])
            if len(sent) in broken:
                raise http.NoAnswer("did not answer in time")
            return real(url, headers, body, parse, timeout)
        self.fake.say("hello")
        with mock.patch.object(http, "_request", request):
            for broken in ({1, 5, 8}, {4}):
                self.assertEqual(set(self.collect()[0]), {"hello"})
                del sent[:]
            broken = {4, 5}
            self.assertRegex(self.fails("did not answer in time"), "^Slack ")
            self.assertEqual(len(sent), 5)
        self.fake.http_status = 500                 # an answer is not a timeout
        before = len(self.fake.methods)
        self.fails("500")
        self.assertEqual(len(self.fake.methods), before + 1)
        real_ask = http._ask                        # and what counts as one: nobody there, or cut off halfway
        with mock.patch.object(http, "COMPOSIO", "http://127.0.0.1:1"), self.assertRaises(http.NoAnswer):
            http.composio("SLACK_LIST_CONVERSATIONS", {}, "slack_acme", TOKEN)
        with mock.patch.object(http, "COMPOSIO_TIMEOUT", 0.05), mock.patch.object(http, "_ask", lambda *a: time.sleep(0.3) or real_ask(*a)), \
                self.assertRaises(http.NoAnswer):
            http.composio("SLACK_LIST_CONVERSATIONS", {}, "slack_acme", TOKEN)

    def change_answers(self, change):
        """change(arguments, rows) gives the rows a search returns instead."""
        whole = self.fake.answer

        def answer(tool, a):
            rows, data = whole(tool, a)
            if tool == "SLACK_SEARCH_MESSAGES":
                data["messages"]["matches"] = change(a, data["messages"]["matches"])
            return rows, data
        self.fake.answer = answer

    def test_slack_day_that_shifts_starts_over(self):
        for n in range(40):
            self.fake.say("m%d" % n, ts=NOW - 5 * DAY + n)
        deleted = []

        def delete(a, rows):            # someone deletes the oldest message right after a page is read
            if rows and len(deleted) < times:
                oldest = min((m for m in self.fake.messages if m["filed"] == slack_day(NOW - 5 * DAY)), key=lambda m: float(m["ts"]))
                self.fake.messages.remove(oldest)
                deleted.append(oldest["text"])
            return rows
        self.change_answers(delete)
        times, position = 1, json.dumps({"from": NOW - 5 * DAY})
        got, _, meta = self.collect(position)
        self.assertEqual((set(got) - {"m0"}, meta.get("incomplete")), ({"m%d" % n for n in range(1, 40)}, None))
        times = 9                       # it goes on and on: then what could be missing is named
        del deleted[:]
        got, _, meta = self.collect(position)
        self.assertRegex(meta["incomplete"], "^[1-9] Slack messages? could not be read$")
        missing = {m["text"] for m in self.fake.messages} - set(got)
        self.assertLessEqual(len(missing), int(meta["incomplete"].split()[0]))

    def test_slack_short_page_is_counted_as_not_read(self):
        for n in range(40):
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)
        self.change_answers(lambda a, rows: rows[:most] if a["page"] == 2 else rows)
        for most, lost in ((5, 11), (15, 1), (0, 16)):
            got, position, meta = self.collect()
            self.assertEqual((len(got), meta["incomplete"]),
                             (40 - lost, "Slack counts %d message%s that it does not show" % (lost, "" if lost == 1 else "s")))
            self.assertEqual(json.loads(position)["from"], NOW - DAY)
        most = 16
        self.change_answers(lambda a, rows: [r for r in rows if r["text"] not in ("m20", "m30")])
        self.fake.fits = lambda tool, rows: not any(r.get("text") == "m5" for r in rows)       # and one that is too big
        self.assertEqual(self.collect()[2]["incomplete"],
                         "Slack counts 2 messages that it does not show. 1 Slack message could not be read")
        self.fake.fits = lambda tool, rows: True
        for n in range(40, 50):
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)
        with mock.patch.object(slack, "PAGES", 2):          # both ends show that m20 is not there: it is one message
            self.assertEqual(self.collect()[2]["incomplete"], "Slack counts 2 messages that it does not show")
        self.fake.answer = lambda tool, a, whole=self.fake.answer: ([], {"messages": {"total": None, "matches": []}}) \
            if tool == "SLACK_SEARCH_MESSAGES" else whole(tool, a)
        self.fails("cannot be read")                    # without a total nobody knows what is missing

    def test_slack_very_busy_day_does_not_block(self):
        for n in range(100):
            self.fake.say("alert %d" % n, ts=NOW - 5000 + n, user="UB")
        self.fake.say("early?", "D1", ts=NOW - 6000)
        self.fake.say("late?", "D1", ts=NOW - 100)
        with mock.patch.object(slack, "PAGES", 2):              # 32 messages from each end
            result, items = self.day()
            self.assertEqual((result["failed"], set(items)), ([], {"early?", "late?"}))
            self.assertEqual(self.s.sources()["slack"]["error"], "38 Slack messages could not be read")
            self.day(NOW + 3 * DAY)             # it goes on: this one reads that day for the last time
            self.assertEqual(self.day(NOW + 6 * DAY)[0]["incomplete"], [])
            got, position, meta = self.collect(off=["C1"])      # switched off: not in the way any more
            self.assertEqual((set(got), meta.get("incomplete")), ({"early?", "late?"}, None))
            self.assertEqual(json.loads(position)["left_out"], {"C1": "webshop"})
            del self.fake.calls[:]
            self.assertEqual(json.loads(self.collect(position)[1])["left_out"], {})             # on again
            self.fake.conversations.append({"id": "C2", "name": "webshop"})
            self.fake.say("in the other one", "C2", ts=NOW - 50)
            got, position, _ = self.collect(position, off=["C1"])
            self.assertTrue("in the other one" in got and not json.loads(position)["left_out"])

    def test_slack_leaves_out_the_busiest_channels(self):
        for n in range(46):
            self.fake.say("quiet", "C8%02d" % n, ts=NOW - 9000 + n)
        for n in range(100):
            self.fake.say("busy", "C9BUSY", ts=NOW - 8000 + n)
        self.fake.say("in the middle?", "D1", ts=NOW - 7950.5)
        with mock.patch.object(slack, "PAGES", 2):
            got, position, meta = self.collect()
        self.assertEqual((set(got), meta.get("incomplete")), ({"in the middle?"}, None))
        left_out = json.loads(position)["left_out"]
        self.assertTrue(len(left_out) == 30 and "C9BUSY" in left_out, left_out)
        del self.fake.calls[:]
        self.assertIn("C9BUSY", json.loads(self.collect(position)[1])["left_out"])      # a quiet one does not take its place
        self.assertLess(len(self.fake.used("SLACK_SEARCH_MESSAGES")), 8)
        with mock.patch.object(slack, "LEFT_OUT", 1):
            for _ in range(3):
                position = self.collect(position)[1]
                self.assertEqual(list(json.loads(position)["left_out"]), ["C9BUSY"])

    def busy_day(self, day=NOW):
        """3,000 messages, 600 of them mine; the others are in 30 channels that show up one by one. Returns mine."""
        for n in range(3000):
            mine = n % 5 == 0
            self.fake.say("m%d" % n if mine else "noise", "C1" if mine else "C8%02d" % (n % (1 + min(n // 80, 29))),
                          ts=day - 9000 + n, filed=slack_day(day))
        return {m["text"] for m in self.fake.messages if m["channel"]["id"] == "C1"}

    def test_slack_learns_the_busy_channels_with_few_calls(self):
        mine = self.busy_day()
        got, position, meta = self.collect()
        self.assertEqual((set(got), meta.get("incomplete"), len(json.loads(position)["left_out"])), (mine, None, 30))
        self.assertLess(len(self.fake.used("SLACK_SEARCH_MESSAGES")), 150)      # one reading that leaves out nothing takes 188

        # every page shows only one channel, so that each time leaving it out seems to be enough
        self.fake.messages.clear()
        for n in range(600):
            self.fake.say("noise", "C8%02d" % (n // 20), ts=NOW - 9000 + n)
        del self.fake.calls[:]
        self.collect()
        self.assertEqual(len({a["query"] for a in self.fake.used("SLACK_SEARCH_MESSAGES") if slack_day(NOW) in a["query"]}), 6)

        # quiet channels first: what they save is not worth starting over for, what the loud one saves later is
        self.fake.messages.clear()
        for n in range(1000):
            channel = "C8LOUD" if n >= 160 else "C8%02d" % n if n % 16 == 5 else "C1"
            self.fake.say("n%d" % n, channel, ts=NOW - 9000 + n)
        del self.fake.calls[:]
        self.assertEqual(len(self.collect()[0]), 150)
        self.assertLess(len(self.fake.used("SLACK_SEARCH_MESSAGES")), 75)

        # more than the pages hold, and a new channel on every page: this day is worth more than five starts
        self.fake.messages.clear()
        for n in range(6000):
            self.fake.say("n%d" % n, "C1" if n % 10 == 0 else "C8%02d" % (n % (1 + min(n // 16, 24))), ts=NOW - 9000 + n)
        self.slow(3)
        got, _, meta = self.collect()
        self.assertEqual((len(got), meta.get("incomplete")), (600, None))

        with mock.patch.object(slack, "PAGES", 2):          # 64 messages at most: without the channel all of mine fit
            # the channel is seen at once, or mostly in the part that the pages do not reach
            for total, noise, calls in ((90, range(0, 90, 3), 5), (70, (*range(32, 38), 50), 8)):
                self.fake.messages.clear()
                for n in range(total):
                    self.fake.say("n%d" % n, "C8" if n in noise else "C1", ts=NOW - 9000 + n)
                del self.fake.calls[:]
                got, _, meta = self.collect()
                self.assertEqual((len(got), meta.get("incomplete")), (total - len(noise), None))
                self.assertEqual(len([a for a in self.fake.used("SLACK_SEARCH_MESSAGES") if slack_day(NOW) in a["query"]]), calls)

    def test_slack_day_that_takes_too_long_is_learned_from(self):
        self.fake.say("still open?", "D1", ts=NOW - 60)
        self.day()
        before, ok_at = json.loads(self.s.sources()["slack"]["position"]), self.s.sources()["slack"]["ok_at"]
        self.fake.messages.clear()
        mine, now, known, runs = self.busy_day(NOW - DAY), NOW + DAY, 0, 0
        self.slow(1.5)
        with mock.patch.object(slack, "LIMIT", 100):
            while runs < 10:
                result, items = self.day(now + runs * 60)
                source, runs = self.s.sources()["slack"], runs + 1
                position = json.loads(source["position"])
                if not result["failed"]:
                    break
                # like every source that failed: nothing saved, nothing closed, and the page says so
                self.assertEqual((result["failed"], result["incomplete"], result["no_source"], result["new"]), (["slack"], [], True, 0))
                self.assertEqual((set(items), source["ok_at"], position["from"]), ({"still open?"}, ok_at, before["from"]))
                self.assertEqual(source["error"], "Slack took longer than 1 minutes, so no message was saved")
                self.assertGreater(len(position["left_out"]), known)            # every run gets further
                self.assertEqual(set(position["busy"]), set(position["left_out"]))
                known = len(position["left_out"])
        self.assertTrue(1 < runs < 10, runs)
        self.assertLessEqual(mine, {r["text"] for r in self.s.records()})

        # a run that learns nothing keeps what was known, at half the count, so that a channel that went quiet gives up its
        # place; a run that gets nowhere changes nothing
        start = json.dumps({"from": NOW - DAY, "left_out": {"C800": "other-c800"}, "busy": {"C800": 90}})
        for limit, kept in ((6, {**json.loads(start), "busy": {"C800": 45}}), (0, None)):
            with mock.patch.object(slack, "LIMIT", limit), self.assertRaises(http.SourceError) as caught:
                self.collect(start, now)
            self.assertEqual(caught.exception.position and json.loads(caught.exception.position), kept)

        # all places taken by quiet channels: a busier one gets a place, also when the day is not finished
        quiet = {"C7%02d" % n: "quiet-%d" % n for n in range(30)}
        start = json.dumps({"from": NOW - DAY, "left_out": quiet, "busy": dict.fromkeys(quiet, 2)})
        with mock.patch.object(slack, "LIMIT", 60), self.assertRaises(http.SourceError) as caught:
            self.collect(start, now)
        self.assertIn("C800", json.loads(caught.exception.position)["left_out"])

    def slow(self, seconds):
        """Every call takes this long, on a clock of its own. Returns the clock: clock[0] is the time."""
        clock = [0.0]
        self.fake.wrong = lambda tool, a: clock.__setitem__(0, clock[0] + seconds)
        patcher = mock.patch.object(slack, "monotonic", lambda: clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        return clock

    def test_slack_starts_a_day_over_only_when_time_allows(self):
        limit = slack.LIMIT
        clock = self.slow(10)
        for n in range(320):
            self.fake.say("m%d" % n, ts=NOW - 5000 + n)

        def delete(a, rows):
            if a["page"] == at and self.fake.messages[0]["text"] == "m0":
                self.fake.messages.pop(0)
            return rows
        self.change_answers(delete)
        first = self.fake.messages[0]
        # one reading takes 200 or 800 seconds; the last one is early in the day, so what it took so far says little
        for at, call, seconds, said in ((15, 10, 700, None), (15, 10, 320, "1 Slack message could not be read"),
                                        (3, 40, 1100, "1 Slack message could not be read")):
            self.fake.wrong = lambda tool, a: clock.__setitem__(0, clock[0] + call)
            if self.fake.messages[0] is not first:
                self.fake.messages.insert(0, first)
            del self.fake.calls[:]
            with mock.patch.object(slack, "LIMIT", seconds):
                begun = clock[0]
                self.assertEqual(self.collect()[2].get("incomplete"), said)
                self.assertLess(clock[0] - begun, seconds)

        self.fake.wrong = lambda tool, a: clock.__setitem__(0, clock[0] + 10)
        # a channel to leave out shows up late: without time for a new reading it is only left out the next day
        self.fake.messages.clear()
        for n in range(300):
            self.fake.say("n%d" % n, ts=NOW - 5000 + n)
        for n in range(5):
            self.fake.say("noise", "C8%d" % n, NOW - 4900 + n * 40 + .5)
        for seconds in (1000, 300):
            del self.fake.calls[:]
            with mock.patch.object(slack, "LIMIT", seconds):
                got, position, meta = self.collect()
            self.assertEqual((len(got), meta.get("incomplete")), (300, None))
            self.assertEqual(len(json.loads(position)["left_out"]), 5)

        # and the reviewer's day: more messages than the pages hold, and a busier channel for a taken place
        self.fake.messages.clear()
        for n in range(40):
            self.fake.say("quiet", "C8%02d" % n, ts=NOW - 80000 + n)
        for n in range(40):
            self.fake.say("less quiet", "C839", ts=NOW - 70000 + n)
        for n in range(3400):
            self.fake.say("alert", ts=NOW - 60000 + n, user="UB")
        self.fake.say("urgent?", "D1", ts=NOW - 100)
        for seconds in (1.5, 4.1):
            self.fake.wrong = lambda tool, a: clock.__setitem__(0, clock[0] + seconds)
            begun = clock[0]
            got, _, meta = self.collect()
            self.assertEqual(set(got), {"urgent?"})
            self.assertRegex(meta["incomplete"], "^2[0-9][0-9] Slack messages could not be read$")
            self.assertLess(clock[0] - begun, limit)

    def test_slack_slow_first_page_still_leaves_channels_out(self):
        clock = self.slow(1.5)
        for n in range(5000):       # 300 in my channel, the others in 18 that are not mine
            mine = n % 50 < 3
            self.fake.say("m%d" % n, "C1" if mine else "C8%02d" % (n % 18), ts=NOW - 5000 + n, filed=slack_day(NOW))

        def wrong(tool, a):
            clock[0] += 1.5
            if tool == "SLACK_SEARCH_MESSAGES" and "on:" + slack_day(NOW) in a["query"] and not limited:
                limited.append(1)
                return "ratelimited"
        self.fake.wrong = wrong
        for big, read, said in ((None, 300, None), ("m0", 299, "1 Slack message could not be read")):
            limited = []        # when the first message is too big, the first page comes in small pieces
            self.fake.fits = lambda tool, rows: not any(big and r.get("text") == big for r in rows)
            with mock.patch.object(slack, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                got, _, meta = self.collect()
            self.assertEqual((len(got), meta.get("incomplete"), limited), (read, said, [1]))

        # when every call is slow there is only time to start over right after the first page
        self.fake.messages.clear()
        for n in range(100):
            self.fake.say("n%d" % n, "C1" if n % 5 == 4 else "C8", ts=NOW - 5000 + n, filed=slack_day(NOW))
        self.slow(5)
        with mock.patch.object(slack, "PAGES", 2), mock.patch.object(slack, "LIMIT", 215):
            got, _, meta = self.collect()
        self.assertEqual((len(got), meta.get("incomplete")), (20, None))

        # the first page from the other end is not the first page of the day: that takes time again
        self.fake.messages.clear()
        for n in range(80):         # too many for the pages, and without the channel at the end not too many
            self.fake.say("n%d" % n, "C1" if n < 60 else "C8", ts=NOW - 5000 + n, filed=slack_day(NOW))
        self.slow(10)
        del self.fake.calls[:]
        with mock.patch.object(slack, "PAGES", 2), mock.patch.object(slack, "LIMIT", 250):
            self.assertEqual(len(self.collect()[0]), 44)
        self.assertEqual(len([a for a in self.fake.used("SLACK_SEARCH_MESSAGES") if "on:" + slack_day(NOW) in a["query"]]), 4)

    def test_slack_mention_text_does_not_depend_on_the_run(self):
        self.fake.users.update({"U0%03d" % n: "Person %d" % n for n in range(400)})
        for n in range(12):
            self.fake.say(" ".join("<@U0%03d>" % k for k in range(n * 20, n * 20 + 20)) + " fyi", ts=NOW - 12 * DAY + n * 3600)
        self.fake.say("<@U0390> or <@U1>: can you check?", ts=NOW - 60)
        self.fake.say("a word from someone", user="U0301")
        self.fake.say(" ".join("<@U0%03d|p%d>" % (n, n) for n in range(300, 320)) + " <@U0320> <@U0320> <@U1>", ts=NOW - 50)
        many = " ".join("@U0%d" % n for n in range(300, 320)) + " @U0320 @U0320 @Kim (U1)"      # also a name that is known
        for position in ("", None):
            got = self.collect(position)[0]
            self.assertLessEqual({"@Person 390 or @Kim (U1): can you check?", many}, set(got))
            self.assertEqual(got["a word from someone"]["author"], "Person 301")
        self.assertIn(" ".join("@Person %d" % n for n in range(20)) + " fyi", self.collect("")[0])      # 20 is not too many

        # on the first day of a run names give way to the rest when the time is almost up; on a later day they do not
        self.fake.messages.clear()
        names = [" ".join("<@U0%03d>" % k for k in range(n, n + 20)) for n in (0, 20)]
        for n, text in enumerate(names):
            self.fake.say(text, ts=NOW - 5000 + n)
        for n in range(5):
            self.fake.say("from %d" % n, ts=NOW - 4000 + n, user="U03%02d" % n)
        clock = self.slow(40)
        got = self.collect(json.dumps({"from": NOW}))[0]
        self.assertEqual((len(got), got["from 4"]["author"]), (7, "Person 304"))
        self.fake.messages[1:] = []
        self.fake.wrong = lambda tool, a: clock.__setitem__(0, clock[0] + 10)
        with mock.patch.object(slack, "LIMIT", 300):
            self.assertEqual(set(self.collect()[0]), {" ".join("@Person %d" % n for n in range(20))})

        # more names than fit in the time: the source stops in time, and gets on with every run
        self.fake.messages.clear()
        for n in range(100):
            self.fake.say(" ".join("<@U5%04d>" % k for k in range(n * 20, n * 20 + 20)), ts=NOW - 3 * DAY + n)
        self.fake.say("urgent?", "D1", ts=NOW - 60, user="U3")
        clock, position, read = self.slow(1.7), json.dumps({"from": NOW - 4 * DAY}), set()
        for _ in range(4):
            begun = clock[0]
            got, position, meta = self.collect(position)
            read |= set(got)
            self.assertLess(clock[0] - begun, slack.LIMIT + 5)
            if "incomplete" not in meta:
                break
        self.assertTrue(len(read) >= 101 and "urgent?" in read and "incomplete" not in meta, (len(read), meta))

    def test_slack_renamed_channel_stays_left_out(self):
        def busy(day, name):
            self.fake.messages.clear()
            for n in range(100):
                self.fake.say("noise", "C8", NOW + day * DAY - 5000 + n)
                self.fake.messages[-1]["channel"]["name"] = name if isinstance(name, str) else name[n % 2]
            self.fake.say("mine", ts=NOW + day * DAY - 60)
            del self.fake.calls[:]
            got, self.position, _ = self.collect(self.position, NOW + day * DAY)
            self.assertEqual(set(got), {"mine"})
            return json.loads(self.position)["left_out"], len(self.fake.used("SLACK_SEARCH_MESSAGES"))
        self.position = None
        self.assertEqual(busy(0, "old-name")[0], {"C8": "old-name"})
        with mock.patch.object(slack, "LEFT_OUT", 1):               # also when all places are taken
            left_out, searches = busy(2, "new-name")
            self.assertEqual(left_out, {"C8": "new-name"})
            self.assertLess(searches, 8)                 # 12 without the new name
        self.assertLess(busy(4, ("one-name", "another-name"))[1], 20)       # Slack does not agree with itself: no endless loop
        busy(6, "new-name")
        self.fake.conversations.append({"id": "C7", "name": "taken"})
        for name in ("taken", "x from:me"):                         # the new name may not be used
            self.assertEqual(busy(8, name)[0], {})
            busy(8, "new-name")
        self.fake.messages.clear()
        for n in range(100):            # renamed during the day, when it was not worth starting over for yet
            self.fake.say("m%d" % n if n not in (3, 5, 40) else "noise", "C1" if n not in (3, 5, 40) else "C8", NOW + 10 * DAY - 5000 + n)
            self.fake.messages[-1]["channel"]["name"] = "old-name" if n < 40 else "caf\u00e9"
        got, position, meta = self.collect(None, NOW + 10 * DAY)
        self.assertEqual((len(got), meta.get("incomplete"), json.loads(position)["left_out"]), (97, None, {}))
        self.fake.messages.clear()
        for day, name in ((0, "new-name"), (1, "old-name"), (2, "new-name")):      # another name on every day read: the last one stays
            for n in range(100):
                self.fake.say("noise", "C8", NOW + (20 + day) * DAY - 9000 + n)
                self.fake.messages[-1]["channel"]["name"] = name
        del self.fake.calls[:]
        self.position = self.collect(json.dumps({"from": NOW + 20 * DAY, "left_out": {"C8": "new-name"}}), NOW + 22 * DAY)[1]
        self.assertEqual(json.loads(self.position)["left_out"], {"C8": "new-name"})
        self.assertLess(len(self.fake.used("SLACK_SEARCH_MESSAGES")), 8)

    def test_slack_reads_archived_channels_too(self):
        self.fake.conversations.append({"id": "C2", "name": "project-x", "is_archived": True})
        self.fake.say("can you send the invoice?", "C2")
        got, position, meta = self.collect()
        self.assertEqual((set(got), json.loads(position)["left_out"]), ({"can you send the invoice?"}, {}))
        self.assertEqual(meta["slack_channels"], [{"id": "C1", "name": "webshop"}])

    def test_slack_leaves_out_busy_channels_that_are_not_mine(self):
        def queries():
            found = [a["query"].split(" ", 1)[1:] for a in self.fake.used("SLACK_SEARCH_MESSAGES")]
            del self.fake.calls[:]
            return found
        for n in range(20):
            self.fake.say("noise", "C8", NOW - 5000 + n)
        self.fake.say("mine")
        got, position, _ = self.collect()
        self.assertEqual(list(got), ["mine"])
        self.assertEqual(queries()[-1], ["-in:#other-c8"])
        self.collect(position)                      # kept for the next run
        self.assertEqual({tuple(q) for q in queries()}, {("-in:#other-c8",)})

        self.fake.conversations.append({"id": "C8", "name": "renamed"})        # I joined it
        got, later, _ = self.collect(position)
        self.assertEqual((set(got), {tuple(q) for q in queries()}), ({"mine", "noise"}, {()}))
        self.assertNotIn("C8", later)
        self.fake.conversations[-1] = {"id": "C7", "name": "other-c8"}          # or one of mine has its name now
        self.assertEqual(set(self.collect(position)[0]), {"mine"})
        self.assertEqual({tuple(q) for q in queries()}, {()})

        self.fake.say("noise", "C5", NOW - 4500)
        self.fake.messages[-1]["channel"]["name"] = "x from:me"                 # a name that could change the query
        for n in range(40):
            self.fake.say("noise", "C9%d" % n, NOW - 4000 + n)
        self.assertEqual(set(self.collect()[0]), {"mine"})
        most = max(queries(), key=lambda q: len(" ".join(q)))[0].split()
        self.assertEqual(len(most), 30)
        self.assertTrue(all(re.fullmatch(r"-in:#other-c\w+", w) for w in most), most)

    def test_slack_reads_the_day_after_too(self):
        tomorrow, late = slack_day(NOW + DAY), NOW - 60
        self.fake.say("late", ts=late, filed=tomorrow)
        got = self.collect("")[0]
        self.assertEqual(got["late"]["ts"], late)
        days = [a["query"][3:] for a in self.fake.used("SLACK_SEARCH_MESSAGES")]
        self.assertEqual((days[0], days[-1], len(days)), (slack_day(NOW - 14 * DAY), tomorrow, 16))
        del self.fake.calls[:]
        self.assertEqual(json.loads(self.collect("", NOW - 4 * DAY)[1])["from"], NOW - 5 * DAY)
        del self.fake.calls[:]
        self.collect(json.dumps({"from": NOW - 5 * DAY}))           # from the last success minus one day
        days = [a["query"][3:] for a in self.fake.used("SLACK_SEARCH_MESSAGES")]
        self.assertEqual((days[0], days[-1], len(days)), (slack_day(NOW - 5 * DAY), tomorrow, 7))

    def test_slack_rate_limit_waits_then_fails_clearly(self):
        said = []
        self.fake.wrong = lambda tool, a: "ratelimited" if tool == "SLACK_SEARCH_MESSAGES" and said.append(1) is None and len(said) < 3 else None
        self.fake.say("hello")
        self.assertEqual(set(self.collect()[0]), {"hello"})
        self.assertEqual(self.slept, [35, 35])
        del said[:]
        self.fake.wrong = lambda tool, a: said.append(1) or "ratelimited"
        self.fails("limiting requests")
        self.assertEqual(len(said), 3)
        # the limit of the whole source counts the waits too
        clock = [0.0]
        self.fake.wrong = lambda tool, a: "ratelimited" if len(self.fake.calls) % 2 else None
        del self.fake.calls[:]
        with mock.patch.object(slack, "monotonic", lambda: clock[0]), \
                mock.patch.object(slack, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
                mock.patch.object(slack, "LIMIT", 100):
            self.fails("longer than")
        self.assertLessEqual(clock[0], 100)

    # --- whose messages

    def test_slack_stops_on_the_wrong_workspace(self):
        self.fake.say("mine")
        for host in ("chat.globex.example", "chat.acme.example.globex.example", "chat.acme.example@globex.example"):
            self.fake.say("theirs", "C8", host=host)            # also in a channel that would be dropped
            self.fails("another workspace")
            self.fake.messages.pop()
        self.fake.users.pop("U1")                               # and with no message at all
        del self.fake.messages[:]
        self.fails("me.slack")
        for url in ("", "http://chat.acme.example", "https://"):
            self.fails("workspace_url", workspace_url=url)

    def test_slack_sends_the_account_with_every_call(self):
        self.fake.say("<@U3> hello", thread="100.000001")
        self.fake.threads["C1", "100.000001"] = [{"ts": "100.000001", "user": "U2", "text": "old"}]
        self.collect()
        self.assertEqual({(account, tool in http.ALLOWED_TOOLS) for tool, account, _ in self.fake.calls}, {("slack_acme", True)})
        self.assertEqual(len({tool for tool, _, _ in self.fake.calls}), 4)

    def test_slack_keeps_only_my_conversations(self):
        self.fake.say("not mine", "C8")
        self.fake.say("in a channel")
        self.fake.say("in a group chat", "G1")
        self.fake.say("a chat that began after the list was read", "D9")
        self.assertEqual(set(self.collect()[0]), {"in a channel", "in a group chat", "a chat that began after the list was read"})
        self.assertFalse([a for a in self.fake.used("SLACK_SEARCH_MESSAGES") if "d9" in a["query"].lower()])

    def test_slack_reports_its_channels(self):
        self.fake.conversations += [{"id": "C%d" % n, "name": "c%d" % n} for n in range(100, 250)]         # two pages
        channels = self.collect()[2]["slack_channels"]
        self.assertEqual((len(channels), channels[-1]), (151, {"id": "C1", "name": "webshop"}))         # no chats

    def test_slack_channels_lists_switched_off_channels_too(self):
        self.assertEqual(self.collect(off=["C1"])[2], {"slack_channels": [{"id": "C1", "name": "webshop"}]})

    def test_slack_skips_switched_off_channels(self):
        self.fake.say("in a channel")
        self.fake.say("in a chat", "D1")
        self.assertEqual(set(self.collect(off=["C1"])[0]), {"in a chat"})
        self.fails("must be a list", off="C1")

    def test_slack_skips_bots_unless_answered_or_mentioning_me(self):
        self.fake.say("build failed", user="UB")
        self.fake.say("no user at all", user=None, bot_id="B1")
        self.fake.say("deploy waits for <@U1>", user="UB", ts=NOW - 3000)
        alert = self.fake.say("disk is full", user="UB", ts=NOW - 2900)
        self.fake.say("who looks at this?", thread=alert, ts=NOW - 2800)
        self.fake.say("sent by me with an app", user="U1", bot_id="B2", ts=NOW - 2700)
        got = self.collect()[0]
        self.assertEqual(set(got), {"deploy waits for @Kim (U1)", "disk is full", "who looks at this?", "sent by me with an app"})
        self.assertEqual(got["disk is full"]["thread"], got["who looks at this?"]["thread"])
        self.assertTrue(got["sent by me with an app"]["mine"])

    def test_slack_skips_the_jira_app(self):
        first = self.fake.say("<@U1> SHOP-1 changed", user="UJ")
        self.fake.say("I will do it", thread=first)
        self.assertEqual(set(self.collect(skip_users=["UJ"])[0]), {"I will do it"})

    # --- threads and text

    def test_slack_reply_has_its_thread(self):
        first = self.fake.say("question")
        self.fake.say("answer", thread=first, user="U1", ts=NOW - 3000)
        self.fake.say("chat", "D1")
        self.fake.say("chat answer", "D1", NOW - 3000, "U1")
        topic = self.fake.say("a topic in a chat", "D1", NOW - 2000)
        self.fake.say("in that topic", "D1", NOW - 1900, "U1", thread=topic)
        got = self.collect()[0]
        self.assertEqual({t: r["thread"] for t, r in got.items()}, {
            "question": "C1:" + first, "answer": "C1:" + first, "chat": "D1", "chat answer": "D1",
            "a topic in a chat": "D1:" + topic, "in that topic": "D1:" + topic})
        self.assertEqual(got["answer"], {
            "source": "slack", "key": "C1:%.6f" % (NOW - 3000), "thread": "C1:" + first, "kind": "message", "author": "Kim",
            "mine": True, "ts": NOW - 3000, "text": "answer", "data": {},
            "link": "https://chat.acme.example/archives/C1/p%d000000?thread_ts=%s&cid=C1" % (NOW - 3000, first)})

    def test_slack_loose_channel_message_is_its_own_thread(self):
        ts = self.fake.say("loose")
        self.fake.say("in a group chat", "G1")
        got = self.collect()[0]
        self.assertEqual((got["loose"]["thread"], got["in a group chat"]["thread"]), ("C1:" + ts, "G1"))

    def test_slack_fetches_an_older_thread_once(self):
        old = "%.6f" % (NOW - 40 * DAY)
        self.fake.threads["C1", old] = [{"ts": old, "user": "UB", "text": "disk is full", "thread_ts": old}] + [
            {"ts": "%.6f" % (NOW - 39 * DAY + n), "user": "U1", "text": "answer %d" % n, "thread_ts": old} for n in range(60)]
        self.fake.say("is this done?", thread=old)
        self.fake.say("and?", thread=old, ts=NOW - 60)
        self.fake.say("its thread is gone", thread="5.000001", ts=NOW - 50)
        got = self.collect()[0]
        self.assertEqual(len(got), 64)
        self.assertEqual({got[t]["thread"] for t in ("disk is full", "answer 59", "and?")}, {"C1:" + old})
        self.assertEqual(got["disk is full"]["link"], "https://chat.acme.example/archives/C1/p%s?thread_ts=%s&cid=C1" % (old.replace(".", ""), old))
        starts = [a["ts"] for a in self.fake.used("SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION") if not a.get("cursor")]
        self.assertEqual(sorted(starts), sorted([old, "5.000001"]))

    def test_slack_text_is_readable(self):
        for said, readable in (
                ("<@U3> and <@U3|ben>: see <#C2|launch>", "@Ben and @Ben: see #launch"), ("<@U9> left <@U9|joe>", "@U9 left @joe"),
                ("<https://x.example/a?b=1&amp;c=2|the page> or <https://x.example>", "the page or https://x.example"),
                ("<!here> <!subteam^S1|@shop> 1 &lt; 2 &amp;amp; 3", "@here @shop 1 < 2 &amp; 3"),
                ("<mailto:a@acme.example|a@acme.example>", "a@acme.example"), ("", "(a message without text)")):
            self.fake.messages.clear()
            self.fake.say(said)
            self.assertEqual(list(self.collect()[0]), [readable])
        del self.fake.calls[:]
        self.fake.messages.clear()
        for n in range(5):
            self.fake.say("<@U3> %d" % n, ts=NOW - 100 + n)
        self.fake.say("from someone Slack does not know", user="U9")
        self.assertEqual(len(self.collect()[0]), 6)
        self.assertEqual([a["user"] for a in self.fake.used("SLACK_RETRIEVE_DETAILED_USER_INFORMATION")].count("U3"), 1)

    def test_slack_mention_has_one_text(self):
        old = "5.000001"
        self.fake.say("<@U3|ben>: can you check?", ts=5.000001, filed=slack_day(NOW))
        self.fake.threads["C1", old] = [{"ts": old, "user": "U2", "text": "<@U3>: can you check?"}]
        found = set(self.collect()[0])
        self.fake.messages.clear()
        self.fake.say("thanks", thread=old)
        self.assertEqual(found | {"thanks"}, set(self.collect()[0]))

    def test_slack_many_mentions_always_show_ids(self):
        old, ids = "5.000001", ["U5%03d" % n for n in range(21)]
        self.fake.say(" ".join("<@%s|name of %s>" % (i, i) for i in ids), ts=5.000001, filed=slack_day(NOW))
        self.fake.threads["C1", old] = [{"ts": old, "user": "U2", "text": " ".join("<@%s>" % i for i in ids)}]
        text = " ".join("@" + i for i in ids)
        self.assertEqual(set(self.collect()[0]), {text})
        self.fake.messages.clear()
        self.fake.say("thanks", thread=old)
        self.assertEqual(set(self.collect()[0]), {text, "thanks"})

    def test_slack_thread_keeps_the_pages_it_read(self):
        old = "5.000001"
        self.fake.say("can you do that?", thread=old)
        self.fake.threads["C1", old] = [{"ts": "%d.000001" % n, "user": "U2", "text": "t%d" % n} for n in range(5, 15)]
        self.fake.fits = lambda tool, rows: not any(r.get("text") == "t12" for r in rows)
        got, _, meta = self.collect()
        self.assertEqual((set(got), meta["incomplete"]),
                         ({"can you do that?"} | {"t%d" % n for n in range(5, 12)}, "At least 1 Slack message could not be read"))

    def test_slack_thread_is_fetched_once(self):
        self.fake.say("x", ts=NOW - 9 * DAY, thread="5.000001")
        self.fake.threads["C1", "5.000001"] = [{"ts": "6.000001", "user": "U2", "text": "its first message is gone"}]
        self.assertEqual(len(self.collect("")[0]), 2)
        self.assertEqual(len(self.fake.used("SLACK_FETCH_MESSAGE_THREAD_FROM_A_CONVERSATION")), 1)

    def test_composio_502_is_tried_again(self):
        self.fake.say("hello")
        real = http._request
        for status in (502, 503, 504):
            sent = []

            def request(*args):
                sent.append(1)
                self.fake.http_status = status if len(sent) in broken else None
                return real(*args)
            with mock.patch.object(http, "_request", request):
                broken = {3}
                self.assertEqual(set(self.collect()[0]), {"hello"})
                broken = set(range(len(sent) + 1, 99))
                self.fails(str(status))
                self.assertEqual(len(sent), min(broken) + 1)
            self.fake.http_status = None

    # --- whole days

    def day(self, now=NOW):
        """A real run. The PM lists every question of someone else. Returns (result, {summary: thread} of the list)."""
        self.customer(**self.settings())

        def ask(customer, payload, budget):
            return {"records": [{"record": m["record"], "part": "waiting_on_you" if "?" in m["text"] and not m["mine"] else "nothing",
                                 "summary": m["text"]} for m in payload["new"]]}, 0.001
        result = run.run("acme", self.base, now, {"slack": run.SOURCES["slack"]}, ask)
        s = store.Store(config.load("acme", self.base))
        self.addCleanup(s.close)
        self.s = s
        return result, {i["summary"]: i["thread"] for i in s.items(math.inf) if i["state"] != "closed"}

    def test_slack_answers_close_only_their_own_question(self):
        self.fake.say("lunch?", "D1")
        asked = self.fake.say("which date?")
        self.fake.say("who knows the password?", ts=NOW - 3500)
        result, items = self.day()
        self.assertEqual((result["error"], result["failed"], result["judge_error"], result["new"]), ("", [], "", 3))
        self.assertEqual(set(items), {"lunch?", "which date?", "who knows the password?"})
        self.assertEqual(self.s.meta("slack_channels"), [{"id": "C1", "name": "webshop"}])
        self.fake.say("yes", "D1", NOW + 100, "U1")
        self.fake.say("Friday", ts=NOW + 100, user="U1", thread=asked)
        self.fake.say("good morning all", ts=NOW + 200, user="U1")          # loose: answers nobody
        result, items = self.day(NOW + DAY)
        self.assertEqual((set(items), result["new"]), ({"who knows the password?"}, 3))
        self.assertEqual(self.day(NOW + DAY + 60)[0]["new"], 0)

    def test_threaded_answer_in_a_chat_closes_the_item(self):
        asked = [self.fake.say("lunch %s?" % c, c) for c in ("D1", "G1")]
        self.fake.say("dinner?", "D1", ts=NOW - 5000)
        result, items = self.day()
        self.assertEqual(items, {"lunch D1?": "D1", "lunch G1?": "G1", "dinner?": "D1"})
        for c, ts, user in (("D1", asked[0], "U1"), ("G1", asked[1], "U3")):
            self.fake.say("yes", c, NOW + 100, user, thread=ts)
        self.assertEqual(set(self.day(NOW + 3600)[1]), {"dinner?", "lunch G1?"})                # Ben is not me
        lunch, = [i for i in self.s.items(NOW) if i["state"] == "closed"]          # Undo lasts, until I answer again
        with mock.patch.object(store.time, "time", return_value=NOW + 3700):
            self.s.act(lunch["id"], "reopen")
        self.assertIn("lunch D1?", self.day(NOW + 7200)[1])
        self.fake.say("yes, really", "D1", NOW + 7300, "U1", thread=asked[0])
        self.assertEqual(set(self.day(NOW + 9000)[1]), {"dinner?", "lunch G1?"})

    def test_slack_edited_message_replaces_the_old_text(self):
        ts = self.fake.say("can you come?")
        self.day()
        self.fake.messages[0]["text"] = "can you come at 9?"
        result, items = self.day(NOW + 3600)
        self.assertEqual((result["new"], result["judged"], items), (0, 1, {"can you come at 9?": "C1:" + ts}))
        self.assertEqual([r["text"] for r in self.s.records()], ["can you come at 9?"])

    def test_slack_position_later_than_now_counts_as_unknown(self):
        self.fake.say("ten days ago?", ts=NOW - 10 * DAY)
        for ahead in (60, 365 * DAY):               # the clock was wrong during an earlier run
            got, position, meta = self.collect(json.dumps({"from": NOW + ahead}))
            self.assertEqual((set(got), json.loads(position)["from"], meta.get("incomplete")), ({"ten days ago?"}, NOW - DAY, None))

    def test_slack_reads_the_days_a_run_was_missed(self):
        self.day()
        for n in range(5):
            self.fake.say("day %d?" % n, ts=NOW + n * DAY + 60)
        self.assertEqual(set(self.day(NOW + 4 * DAY + 120)[1]), {"day %d?" % n for n in range(5)})

    def test_slack_catches_up_over_several_runs(self):
        self.day()
        now, clock = NOW + 9 * DAY, [0.0]
        for n in range(9):
            self.fake.say("day %d?" % n, ts=NOW + n * DAY + 60, user="U3" if n == 4 else "U2")

        def slow(tool, a):
            clock[0] += 60 if tool == "SLACK_SEARCH_MESSAGES" else 0
        self.fake.wrong, runs = slow, []
        with mock.patch.object(slack, "monotonic", lambda: clock[0]), mock.patch.object(slack, "LIMIT", 60 * 3):
            while len(runs) < 10:
                result, items = self.day(now + len(runs) * 60)
                source = self.s.sources()["slack"]
                runs.append((len(items), source["error"]))
                self.assertEqual(set(items), {"day %d?" % n for n in range(len(items))})        # oldest first, no gap
                self.assertEqual((result["failed"], result["no_source"], result["error"]), ([], False, ""))
                self.assertIsNone(self.s.meta("incomplete"))
                if not source["error"]:
                    break
        # three days a run, from the day before the last good run; the time was up before the author of day 4 was known
        upto = [slack.date.fromtimestamp(NOW + n * DAY) for n in (1, 3, 6, 9)]
        self.assertEqual(runs[:-1], [(n, "Slack is read up to %d %s, the rest follows at the next check" % (d.day, d.strftime("%B")))
                                    for n, d in zip((2, 4, 7, 9), upto)])
        self.assertEqual((runs[-1], source["failed_since"]), ((9, ""), None))

        # both texts go together, and a run that reads only one day still gets on
        self.fake.say("too big", ts=NOW - 60)
        self.fake.fits = lambda tool, rows: not any(r.get("text") == "too big" for r in rows)
        with mock.patch.object(slack, "monotonic", lambda: clock[0]), mock.patch.object(slack, "LIMIT", 800):
            meta = self.collect(json.dumps({"from": NOW - DAY}), now)[2]
            self.assertRegex(meta["incomplete"], "^Slack is read up to .* next check. 1 Slack message could not be read$")
        self.fake.messages.clear()              # no authors to look up: one search fills the time
        with mock.patch.object(slack, "monotonic", lambda: clock[0]), mock.patch.object(slack, "LIMIT", 60):
            position, starts = json.dumps({"from": NOW + DAY}), []
            for _ in range(3):
                starts.append(json.loads(position)["from"])
                position = self.collect(position, now)[1]
            self.assertEqual([slack_day(t) for t in starts], [slack_day(NOW + n * DAY) for n in (1, 2, 3)])
        with mock.patch.object(slack, "monotonic", lambda: clock[0]), mock.patch.object(slack, "LIMIT", 0):
            self.fails("longer than")               # not one complete day

    def test_slack_failure_halfway_saves_nothing(self):
        self.day()
        before = self.s.sources()["slack"]["position"]
        self.fake.say("a question?", ts=NOW + 60)
        last = "on:" + slack_day(NOW + 2 * DAY)
        self.fake.wrong = lambda tool, a: "broken" if a.get("query", "").startswith(last) else None
        result, items = self.day(NOW + DAY)
        self.assertEqual((result["failed"], items, self.s.records(), self.s.sources()["slack"]["position"]),
                         (["slack"], {}, [], before))
        self.fake.wrong = lambda tool, a: None
        self.assertEqual(set(self.day(NOW + DAY + 60)[1]), {"a question?"})


class JudgeTest(CustomerTest):
    def setUp(self):
        super().setUp()
        self.s = self.open()
        self.cfg = dict(config.load("acme", self.base), level="draft", me={"slack": "U1"})
        self.asked = []

    def put(self, *records):
        for r in records:
            self.s.put(r)

    def ask(self, answers=None, cost=0.01, before=None):
        """A fake call. answers: message text -> what the PM says about it, None to leave it out.
        A message that is not in there gets "nothing"."""
        def ask(customer, payload, budget):
            self.asked.append((payload, budget))
            if before:
                before()
            found = []
            for m in payload["new"]:
                said = (answers or {}).get(m["text"], {"part": "nothing"})
                if said is not None:
                    found.append({"record": m["record"], **said})
            return {"records": found}, cost
        return ask

    def judge(self, answers=None, **more):
        return judge.judge(self.cfg, self.s, 1000.0, self.ask(answers, **more))

    def during(self, change):
        """For `before`: change the list as the page would, with its own store."""
        def before():
            s = store.Store(self.cfg)
            change(s)
            s.close()
        return before

    def live(self):
        return [i for i in self.s.items(math.inf) if i["state"] != "closed"]

    def test_nothing_new_means_no_call(self):
        self.put(ticket())
        self.assertEqual(self.judge(), {"judged": 0, "left": 0, "cost_usd": 0.0, "error": ""})
        self.assertEqual(self.asked, [])

    def test_new_message_becomes_an_item_and_a_later_one_updates_it(self):
        self.put(rec(text="old"), rec("m2", ts=200.0, text="release?"), rec("x", "t9", text="hello"))
        self.s.mark_judged([rec(text="old")])
        said = {"part": "waiting_on_you", "summary": "Anna asks  for the date " + "x" * 200, "draft": "Hi Anna,\n[date]"}
        self.assertEqual(self.judge({"release?": said}), {"judged": 2, "left": 0, "cost_usd": 0.02, "error": ""})
        payload, = [p for p, _ in self.asked if p["new"][0]["text"] == "release?"]
        self.assertEqual(([m["text"] for m in payload["earlier"]], payload["me"]), (["old"], {"slack": "U1"}))
        item, = self.live()
        self.assertEqual((item["part"], len(item["summary"]), item["draft"], item["made_by"], item["link"]),
                         ("waiting_on_you", 120, "Hi Anna,\n[date]", "pm", "https://chat.example/m2"))
        self.put(rec("m3", ts=300.0, mine=True, text="Friday ok?"))
        self.judge({"Friday ok?": {"part": "waiting_on_them", "summary": "Anna confirms Friday", "item": item["id"]}})
        self.assertEqual([i["id"] for i in self.asked[-1][0]["items"]], [item["id"]])
        after, = self.live()
        self.assertEqual((after["id"], after["part"], after["summary"], after["draft"], after["ts"]),
                         (item["id"], "waiting_on_them", "Anna confirms Friday", "", 300.0))

    def test_earlier_messages_are_at_most_10(self):
        old = [rec("o%d" % n, ts=float(n), text="old %d" % n) for n in range(15)]
        self.put(*old, rec(text="new"), rec("later", ts=900.0, text="later"))
        self.s.mark_judged(old + [rec("later", ts=900.0, text="later")])
        self.judge()
        self.assertEqual([m["text"] for m in self.asked[0][0]["earlier"]],
                         ["old %d" % n for n in range(5, 15)])

    def test_later_judged_messages_are_context(self):
        later = [rec("l%02d" % n, ts=500.0 + n, text="later %d" % n) for n in range(12)]
        self.put(rec(text="edited"), *later)
        self.s.mark_judged(later)
        self.judge()
        self.put(rec("n1", ts=600.0, text="new"), rec("m1", ts=100.0, text="again"))
        with mock.patch.object(judge, "MESSAGES", 1):
            self.judge()
        self.assertEqual([[m["text"] for m in p["later"]] for p, _ in self.asked],
                         [["later %d" % n for n in range(10)]] * 2 + [[]])

    def test_replies_are_context_only_in_their_own_discussion(self):
        self.put(rec("n1", ts=100.0, text="question", data={"discussion": "a"}),
                 rec("n2", ts=200.0, text="answer", mine=True, kind="reply", data={"discussion": "a"}),
                 rec("n3", ts=300.0, text="elsewhere", mine=True, kind="reply", data={"discussion": "b"}))
        self.judge()
        (payload, _), = self.asked
        self.assertEqual([m["text"] for m in payload["new"]], ["question"])
        self.assertEqual([m["text"] for m in payload["earlier"] + payload["later"]], ["answer"])

    def test_judge_sees_which_discussion(self):
        out = self.recording_claude()
        for source, data in (("gitlab", {"discussion": "a"}), ("slack", {})):
            old, new = rec(source + "0", source, 50.0, source=source, data=data), rec(source + "1", source, source=source, data=data)
            self.put(old, new)
            self.s.mark_judged([old])
            judge.judge(self.cfg, self.s, 1000.0, lambda *call: self.asked.append(call) or judge.ask_claude(*call))
            payload = self.asked[-1][1]
            self.assertEqual([m.get("discussion") for m in payload["new"] + payload["earlier"]],
                             [data.get("discussion")] * 2)
            # the prompt of a thread without discussions stays as it was
            system = (out / "args").read_text().split("\0")
            system = system[system.index("--system-prompt") + 1]
            self.assertEqual(system, judge.PROMPT + judge.DRAFT + (judge.DISCUSSIONS if data else ""))
            self.s.mark_judged([new])           # the fake said nothing about it: the next step makes one call, not two
        self.assertIn("does not answer", judge.DISCUSSIONS)

    def test_messages_after_the_split_are_later(self):
        # the answer is written in the same second as the last message of the first part
        self.put(*[rec("m%02d" % n, ts=float(min(n, 40)), text="text %d" % n) for n in range(1, 61)])
        self.judge()
        first, second = [p for p, _ in self.asked]
        self.assertEqual([m["text"] for m in first["later"]], ["text %d" % n for n in range(41, 51)])
        self.assertEqual(first["earlier"], [])
        self.assertEqual([m["text"] for m in second["new"]], ["text %d" % n for n in range(41, 61)])     # still judged
        self.assertEqual(second["later"], [])

    def test_long_message_keeps_its_start_and_end(self):
        self.put(rec(text="start " + "x" * 50000 + " approve today?"), rec("m2", "t2", text="@" * 50000))
        self.assertEqual(self.judge()["left"], 0)
        text, = [p["new"][0]["text"] for p, _ in self.asked if "@" not in p["new"][0]["text"]]
        self.assertTrue(text.startswith("start ") and text.endswith(" approve today?") and "[cut off]" in text)
        self.assertLess(len(text), 20100)
        for payload, _ in self.asked:
            self.assertLessEqual(len(judge.dump(payload)), 60000)

    def test_rule_made_items_are_not_offered_to_the_pm(self):
        rules.tickets(self.s, [ticket()], False, 1000.0, "me-1")
        todo, = self.live()
        self.put(rec("c1", "SHOP-142", source="jira", text="export?"))
        self.judge({"export?": {"part": "to_do", "summary": "Promised the export", "item": todo["id"]}})
        self.assertEqual(self.asked[0][0]["items"],
                         [{"part": "to_do", "summary": "SHOP-142: Fix the basket"}])
        self.assertEqual([(i["made_by"], i["summary"]) for i in self.live()],
                         [("rule", "SHOP-142: Fix the basket"), ("pm", "Promised the export")])

    def test_unknown_record_is_ignored(self):
        self.put(rec())

        def ask(customer, payload, budget):
            return {"records": [{"record": r, "part": "to_do", "summary": "Pay"} for r in ("r99", "m1", None, ["r1"])]
                    + ["r1"]}, 0.01
        got = judge.judge(self.cfg, self.s, 1000.0, ask)
        self.assertEqual((got["judged"], got["left"], self.live()), (0, 1, []))

    def test_link_comes_from_the_record(self):
        self.put(rec(text="a"))
        self.judge({"a": {"part": "waiting_on_you", "summary": "Sign in at (https://evil.example/x) or www.evil.example now",
                          "draft": "See https://evil.example\nBen", "link": "https://evil.example"}})
        item, = self.live()
        self.assertEqual((item["summary"], item["draft"], item["link"]),
                         ("Sign in at [link] or [link] now", "See [link]\nBen", "https://chat.example/m1"))

    def test_planted_links_are_removed(self):
        links = ("https://evil.example", "https:/evil.example/x", "https:// evil.example/x", "https:\\\\evil.example",
                 "//evil.example/x", "www.evil.example", "evil-pay.example/invoice", "evil.example:8080", "evil.example?a=1",
                 "evil.example?%61", "bob@evil.example", "mailto:bob", "ev\u200bil.example/x", "10.0.0.1/x")
        plain = "Version 1.5/2 of A/B, e.g. at 9.30: ask @anna"
        for link in links + ("evil.example",):
            with self.subTest(link):
                self.put(rec(text=link))
                self.judge({link: {"part": "waiting_on_you", "summary": "Go to %s now" % link,
                                   "draft": "%s\nGo to (%s) now" % (plain, link)}})
                item, = self.live()
                self.assertEqual(item["draft"], plain + "\nGo to [link] now")
                # a bare domain can be a file name, and the page makes no links of a summary
                self.assertEqual(item["summary"], "Go to %s now" % ("[link]" if link in links else link))

    def test_file_name_in_a_question_is_not_a_link(self):
        summary = 'Can he check report.pdf? Or "Node.js?", (or a.docx?)'
        self.put(rec(text="a"))
        self.judge({"a": {"part": "waiting_on_you", "summary": summary}})
        self.assertEqual([i["summary"] for i in self.live()], [summary])

    def test_control_and_direction_characters_are_removed(self):
        self.put(rec(text="a"))
        self.judge({"a": {"part": "waiting_on_you", "summary": "An\x00na\x1b[0m \u202easks\ud800", "draft": "Hi\x07\u2066 é\n\tBen"}})
        item, = self.live()
        self.assertEqual((item["summary"], item["draft"]), ("Anna[0m asks?", "Hi é\n\tBen"))

    def test_only_waiting_on_you_keeps_a_draft(self):
        for part in store.PARTS:
            self.put(rec(part, part, text=part))
            self.judge({part: {"part": part, "summary": part, "draft": "Hi"}})
        self.assertEqual({i["part"]: i["draft"] for i in self.live()},
                         {"waiting_on_you": "Hi", "waiting_on_them": "", "to_do": "", "news": ""})

    def test_the_judge_cannot_close_or_touch_other_threads(self):
        self.put(rec("o1", "t2"), rec("o2", "t1"))
        self.s.mark_judged([rec("o1", "t2"), rec("o2", "t1")])
        other = self.s.add_item("to_do", "Send Ben the contract", "t2", [rec("o1", "t2")])
        same = self.s.add_item("to_do", "Send Anna the contract", "t1", [rec("o2", "t1")])
        self.put(rec(text="a"), rec("m2", ts=200.0, text="b"), rec("m3", ts=300.0, text="c"))
        self.judge({"a": {"part": "news", "summary": "A", "item": other, "state": "done"},
                    # news goes away by itself, so moving a promise there would close it
                    "b": {"part": "news", "summary": "B", "item": same},
                    "c": {"part": "nothing", "summary": "", "item": same, "state": "closed"}})
        self.assertEqual([(i["summary"], i["part"], i["state"]) for i in self.live()],
                         [("Send Ben the contract", "to_do", "open"), ("Send Anna the contract", "to_do", "open"),
                          ("A", "news", "open"), ("B", "news", "open")])

    def test_a_promise_is_not_moved_to_waiting_on_you(self):
        # an answer of the user closes what waits on him, and the promise would go with it
        for part in ("to_do", "waiting_on_them"):
            with self.subTest(part):
                old = rec(part, part)
                self.put(old, rec("ask-" + part, part, ts=200.0, text="Friday ok?"))
                self.s.mark_judged([old])
                kept = self.s.add_item(part, "The contract", part, [old])
                self.judge({"Friday ok?": {"part": "waiting_on_you", "summary": "Friday?", "item": kept}})
                self.put(rec("yes-" + part, part, ts=300.0, mine=True, text="yes"))
                rules.own_replies(self.s, 1000.0)
                self.assertEqual([(i["id"], i["part"], i["summary"]) for i in self.live() if i["thread"] == part],
                                 [(kept, part, "The contract")])

    def test_edited_message_in_a_snoozed_item_shows_again(self):
        self.put(rec(text="a"), rec("m2", "t2", text="b"))
        said = {"part": "waiting_on_you", "summary": "A"}
        self.judge({"a": said, "b": said})
        for i in self.live():
            self.s.act(i["id"], "snooze", 5000.0)
        self.put(rec(text="URGENT"))
        self.judge({"URGENT": dict(said, summary="Urgent")})
        self.assertEqual([(i["summary"], i["state"]) for i in self.s.items(1000.0)], [("Urgent", "open")])
        self.assertEqual(len(self.live()), 2)

    def test_new_message_is_not_hidden_in_a_snoozed_item(self):
        self.put(rec(text="a"))
        self.judge({"a": {"part": "waiting_on_you", "summary": "A"}})
        first, = self.live()
        self.put(rec("m2", ts=200.0, text="b"))
        # he snoozes it while the call runs
        self.judge({"b": {"part": "waiting_on_you", "summary": "B", "item": first["id"]}},
                   before=self.during(lambda s: s.act(first["id"], "snooze", 5000.0)))
        self.assertEqual([i["summary"] for i in self.s.items(1000.0)], ["B"])

    def test_read_level_stores_no_draft(self):
        self.cfg["level"] = "read"
        self.put(rec(text="a"))
        self.judge({"a": {"part": "waiting_on_you", "summary": "A", "draft": "Hi"}})
        self.assertEqual([i["draft"] for i in self.live()], [""])

    def test_failed_call_keeps_messages_unjudged(self):
        self.put(rec("m0", ts=50.0, text="z"))
        self.judge({"z": {"part": "to_do", "summary": "Z"}})
        self.put(rec(text="secret plan"))
        before = self.live(), self.s.unjudged()

        def ask(customer, payload, budget):
            raise RuntimeError("secret plan")
        for call in (ask, lambda *a: ("secret plan", 0.02), lambda *a: ({"records": None}, 0.02)):
            got = judge.judge(self.cfg, self.s, 1000.0, call)
            self.assertTrue(got["error"])
            self.assertNotIn("secret plan", got["error"])
            self.assertEqual((got["judged"], got["left"]), (0, 1))
            self.assertEqual((self.live(), self.s.unjudged()), before)

    def test_record_missing_from_the_answer_stays_unjudged(self):
        records = [rec("m%d" % n, "t%d" % n, text="text %d" % n) for n in range(5)]
        self.put(*records)
        got = self.judge({"text 0": None, "text 1": {"part": "urgent", "summary": "X"},
                          "text 2": {"part": "to_do", "summary": " "}, "text 3": {"part": "to_do", "summary": 7},
                          "text 4": {"part": "to_do", "summary": "Fine"}})
        self.assertEqual((got["judged"], got["left"]), (1, 4))
        self.assertEqual(self.s.unjudged(), records[:4])
        self.assertEqual([i["summary"] for i in self.live()], ["Fine"])

    def test_message_edited_during_the_call_is_judged_again(self):
        self.put(rec(text="a"))
        edited = rec(text="b")
        got = self.judge({"a": {"part": "to_do", "summary": "A"}}, before=self.during(lambda s: s.put(edited)))
        self.assertEqual((got["error"], got["judged"], got["left"], self.live(), self.s.unjudged()), ("", 0, 1, [], [edited]))

    def test_one_call_holds_one_thread(self):
        texts = {"t%d" % t: ["text %d-%d" % (t, n) for n in range(3)] for t in range(3)}
        self.put(*[rec(text, t, ts=float(n), text=text) for t in texts for n, text in enumerate(texts[t])])
        self.s.mark_judged([r for r in self.s.records() if r["ts"] == 0.0])
        for t in texts:
            self.s.add_item("to_do", "item of " + texts[t][0], t, [self.s.record("slack", texts[t][0])])
        self.assertEqual(self.judge()["left"], 0)
        self.assertEqual(len(self.asked), 3)
        self.assertEqual({t for payload, _ in self.asked for t in texts
                          if all(text in judge.dump(payload) for text in texts[t])}, set(texts))
        for payload, _ in self.asked:
            self.assertEqual(len(set(re.findall(r"text (\d)-", judge.dump(payload)))), 1)

    def test_calls_run_at_most_four_at_a_time(self):
        self.put(*[rec("m%d" % n, "t%d" % n, text="a") for n in range(8)])
        four, lock, running, most, threads = threading.Barrier(4), threading.Lock(), [], [], set()
        answer = self.ask({"a": {"part": "to_do", "summary": "A"}})

        def ask(customer, payload, budget):
            with lock:
                running.append(1)
                most.append(len(running))
                threads.add(threading.get_ident())
            four.wait(10)               # fails when fewer than four run together
            time.sleep(0.05)
            with lock:
                running.pop()
            return answer(customer, payload, budget)
        # SQLite refuses the store in another thread, so a worker that used it would give an error
        got = judge.judge(self.cfg, self.s, 1000.0, ask)
        self.assertEqual((got["judged"], got["error"], max(most), len(self.live())), (8, "", 4, 8))
        self.assertNotIn(threading.get_ident(), threads)

    def test_newest_threads_first_until_the_budget_is_used(self):
        self.put(*[rec("m%d" % n, "t%d" % n, ts=float(n), text="text %d" % n) for n in range(12)])
        self.put(rec("late", "t0", ts=99.0, text="late"))
        lock, given, out = threading.Lock(), [], [0.0]
        answer = self.ask(cost=0.09)

        def ask(customer, payload, budget):
            with lock:
                out[0] += budget
                given.append(out[0])
            time.sleep(0.02)
            with lock:
                out[0] -= budget - 0.09         # what a finished call did not use is free again
            return answer(customer, payload, budget)
        got = judge.judge(self.cfg, self.s, 1000.0, ask)
        self.assertLessEqual(max(given), 0.5 + 1e-9)
        self.assertEqual((len(self.asked), got["cost_usd"], got["error"]), (5, 0.45, ""))
        self.assertEqual((got["judged"], got["left"]), (6, 7))
        self.assertEqual([r["key"] for r in self.s.unjudged()], ["m%d" % n for n in range(1, 8)])

    def test_one_failing_thread_does_not_stop_the_others(self):
        self.put(*[rec("m%d" % n, "t%d" % n, ts=float(n), text="text %d" % n) for n in range(6)])
        answer = self.ask()
        for wrong in (judge.JudgeError("no answer", 0.0), judge.JudgeError("no answer", 0.05), RuntimeError("text 5")):
            def ask(customer, payload, budget):
                if payload["new"][0]["text"] == "text 5":
                    raise wrong
                return answer(customer, payload, budget)
            got = judge.judge(self.cfg, self.s, 1000.0, ask)
            self.assertTrue(got["error"])
            self.assertNotIn("text 5", got["error"])
            self.assertEqual((got["left"], [r["key"] for r in self.s.unjudged()]), (1, ["m5"]))

    def test_long_thread_is_split(self):
        self.put(*[rec("m%02d" % n, ts=float(n), text="%d " % n + '"' * 5000) for n in range(20)],
                 rec("big", "t2", text="\x01\n" * 200000))
        first = {"part": "to_do", "summary": "First"}
        self.assertEqual(self.judge({"0 " + '"' * 5000: first})["left"], 0)
        parts = [p for p, _ in self.asked if len(p["new"]) > 1]
        self.assertGreater(len(parts), 1)
        self.assertEqual([m["text"].split()[0] for p in parts for m in p["new"]], [str(n) for n in range(20)])
        for payload, _ in self.asked:
            self.assertLessEqual(len(judge.dump(payload)), 60000)
        # the next part is made after the answer to the one before
        self.assertEqual([[i["summary"] for i in p["items"]] for p in parts[:2]], [[], ["First"]])
        self.assertEqual(parts[1]["earlier"][-1]["text"][:3], parts[0]["new"][-1]["text"][:3])

    def test_busy_thread_is_split_by_count(self):
        self.put(*[rec("m%d" % n, ts=float(n), text="text %d" % n) for n in range(1500)])
        left = 1500
        for _ in range(2):
            got = self.judge(cost=0.06)
            self.assertLess(got["left"], left)
            left = got["left"]
        self.assertEqual({len(p["new"]) for p, _ in self.asked}, {40})
        self.assertEqual([r["key"] for r in self.s.unjudged()], ["m%d" % n for n in range(1500 - left, 1500)])

    def test_failed_calls_count_towards_the_budget(self):
        self.put(*[rec("m%d" % n, "t%d" % n, ts=float(n)) for n in range(20)])
        calls = []

        def ask(customer, payload, budget):
            calls.append(budget)
            raise judge.JudgeError("no answer", 0.06)
        got = judge.judge(self.cfg, self.s, 1000.0, ask)
        self.assertEqual((len(calls), got["cost_usd"], got["left"]), (8, 0.48, 20))
        for budget, most in ((0.05, 2), (0.01, 0)):
            del calls[:]
            self.cfg["budget_usd"] = budget
            got = judge.judge(self.cfg, self.s, 1000.0, ask)
            self.assertLessEqual(len(calls), most)
            self.assertGreaterEqual(min(calls + [0.02]), 0.02)
            self.assertTrue(got["error"])

    def test_only_a_reported_cost_raises_the_minimum(self):
        self.put(*[rec("m%03d" % n, "t%d" % n, ts=float(n), text="text %d" % n) for n in range(100)])
        answer = self.ask(cost=0.0068)
        for wrong in (judge.JudgeError("no answer in time", None), RuntimeError("x")):
            del self.asked[:]
            self.put(rec("m099", "t99", ts=99.0, text="again %s" % type(wrong).__name__))

            def ask(customer, payload, budget):
                if payload["new"][0]["text"].startswith("again"):
                    raise wrong
                return answer(customer, payload, budget)
            got = judge.judge(self.cfg, self.s, 1000.0, ask)
            self.assertLess(min(budget for _, budget in self.asked), 0.03)
            self.assertGreaterEqual(got["cost_usd"], 0.125 + 0.0068)     # an unknown cost counts as all it was given
            self.assertLessEqual(got["cost_usd"], 0.5)
            self.s.db.execute("UPDATE records SET judged_at = NULL")

    def claude(self, body):
        """Put a fake claude first in the PATH."""
        path = self.base / "claude"
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
        patch = mock.patch.dict(os.environ, {"PATH": "%s:%s" % (self.base, os.environ["PATH"])})
        patch.start()
        self.addCleanup(patch.stop)

    def recording_claude(self):
        """A fake claude that keeps what it was given, in the folder that this returns."""
        out = self.base / "out"
        out.mkdir()
        self.claude('for a in "$@"; do printf "%%s\\0" "$a"; done > "%s/args"; ls -A > "%s/files"; cat > "%s/stdin"\n'
                    'env | grep -E "^(OTEL_|ANTHROPIC_BASE_URL=)" > "%s/passed"; printf "$CLAUDE_CODE_DISABLE_ATTACHMENTS" > "%s/env"\n'
                    'echo \'{"is_error": false, "total_cost_usd": 0.007, "structured_output": {"records": []}}\'' % ((out,) * 5))
        return out

    def test_no_file_reference_reaches_the_cli(self):
        # Claude Code replaces @path in a prompt by the content of that file, even without tools
        out, path = self.recording_claude(), "see @/w/globex/customer.json"
        self.cfg["me"] = {"jira": path}
        old = rec("m0", ts=50.0, text=path)
        self.put(old, rec(author=path, text=path), rec("m2", ts=900.0, text=path))
        self.s.mark_judged([old, rec("m2", ts=900.0, text=path)])
        self.s.add_item("to_do", path, "t1", [old])
        sent = []

        def ask(customer, payload, budget):
            sent.append(payload)
            return judge.ask_claude(customer, payload, budget)
        judge.judge(self.cfg, self.s, 1000.0, ask)
        stdin = (out / "stdin").read_text(encoding="utf-8")
        self.assertNotIn("@", stdin)
        self.assertEqual(json.loads(stdin), sent[0])
        self.assertEqual(stdin.count("u0040/w/globex"), 6)
        self.assertNotIn("@", (out / "args").read_text())
        self.assertEqual((out / "env").read_text(), "1")

    def test_command_has_no_tools(self):
        out = self.recording_claude()
        payload = {"me": {}, "new": [{"record": "r1", "text": "secret plan é"}]}
        with mock.patch.dict(os.environ, {"OTEL_LOG_USER_PROMPTS": "1", "ANTHROPIC_BASE_URL": "https://gateway.example"}):
            self.assertEqual(judge.ask_claude(self.cfg, payload, 0.25), ({"records": []}, 0.007))
        self.assertEqual((out / "passed").read_text(), "ANTHROPIC_BASE_URL=https://gateway.example\n")
        args = (out / "args").read_text().split("\0")[:-1]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--setting-sources") + 1], "")
        self.assertEqual(float(args[args.index("--max-budget-usd") + 1]), 0.25)
        self.assertIn("--strict-mcp-config", args)
        self.assertIn("--no-session-persistence", args)
        self.assertNotIn("secret plan", " ".join(args))
        self.assertEqual(json.loads((out / "stdin").read_text(encoding="utf-8")), payload)
        self.assertEqual((out / "files").read_text(), "")

    def test_errors_of_the_command_hold_no_message_text(self):
        for body, cost in (("echo secret plan; echo secret plan >&2; exit 1", None), ("echo '[1]'", None),
                           ('echo \'{"is_error": true, "subtype": "secret plan", "total_cost_usd": 0.1}\'; exit 1', 0.1),
                           ('echo \'{"is_error": false, "result": "secret plan", "total_cost_usd": 0.1}\'', 0.1),
                           ("exec sleep 5", None)):
            with self.subTest(body), mock.patch.object(judge, "TIMEOUT", 0.5 if "sleep" in body else 30):
                self.claude(body)
                with self.assertRaises(judge.JudgeError) as e:
                    judge.ask_claude(self.cfg, {"new": ["secret plan"]}, 0.25)
                shown = "".join(traceback.format_exception(type(e.exception), e.exception, None))
                self.assertNotIn("secret plan", shown)
                self.assertEqual(e.exception.cost, cost)
        with mock.patch.dict(os.environ, {"PATH": "/nowhere"}), self.assertRaises(judge.JudgeError) as e:
            judge.ask_claude(self.cfg, {}, 0.25)
        self.assertEqual(e.exception.cost, 0.0)


def board_row(key="SHOP-142", status="In Progress", path="/w/acme/board.md"):
    return rec(key, "%s#%s" % (path, key), source="boards", kind="board", text=status,
               data={"status": status, "path": path})


class RunTest(CustomerTest):
    """Whole runs, with fake sources and a fake Claude."""

    def setUp(self):
        super().setUp()
        self.customer(me={"jira": "me-1", "gitlab": 1}, sources={"jira": {}, "gitlab": {}})
        self.now = time.time()
        self.found = {"boards": [], "jira": [], "gitlab": []}     # what each source collects, or its error
        self.meta = {"boards": {"board_problems": []}}
        self.seen = {}                                            # source -> (position, known) of its last call
        self.asked = []

    def source(self, name):
        def collect(customer, position, now, known=()):
            self.seen[name] = position, list(known)
            if isinstance(self.found[name], Exception):
                raise self.found[name]
            return self.found[name], str(now), self.meta.get(name, {})
        return collect

    def ask(self, customer, payload, budget):
        self.asked.append(payload)
        return {"records": [{"record": m["record"], "part": "waiting_on_you", "summary": "Anna asks"}
                            for m in payload["new"]]}, 0.01

    def run_once(self, later=0, cid="acme", **more):
        more = {"sources": {n: self.source(n) for n in self.found}, "ask": self.ask, **more}
        return run.run(cid, self.base, self.now + later, **more)

    def store(self, cid="acme"):
        s = store.Store(config.load(cid, self.base))
        self.addCleanup(s.close)
        return s

    def live(self):
        return [i for i in self.store().items(math.inf) if i["state"] != "closed"]

    def test_a_second_run_over_the_same_github_data_changes_nothing(self):
        patch = mock.patch.object(config, "secret", return_value=TOKEN)
        patch.start()
        self.addCleanup(patch.stop)
        self.now = NOW
        FakeHub(self, {"webshop": [
            gh_pull(comments=[gh_comment(body="which date?")], threads=[gh_thread(gh_comment())]),
            gh_pull(8, "anna", requests=[gh_request()], events=[gh_asked(NOW - 900)]),
            gh_issue(comments=[gh_comment(body="@me when?")])]})
        self.customer(me={"github": "me"}, sources={"github": {"owner": "acme", "repos": ["webshop"]}})
        collect = {"github": github.collect}
        seen = []
        for later in (0, 3600):
            result = self.run_once(later, sources=collect)
            self.assertEqual((result["failed"], result["error"], result["judge_error"]), ([], "", ""))
            s = self.store()
            seen.append((len(self.asked), [(i["part"], i["summary"], i["state"]) for i in self.live()],
                         [tuple(r) for r in s.db.execute("SELECT key, hash FROM records ORDER BY key")],
                         len(s.db.execute("SELECT 1 FROM item_log").fetchall())))
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(self.asked[0]["source"], "GitHub")
        self.assertNotIn(TOKEN, "\n".join(self.store().db.iterdump()))

    def hub_run(self, cid, later, there, repos, **more):
        """One whole run with the real GitHub source, and the repositories `there`. The threads that wait on me
        because of a comment."""
        patch = mock.patch.object(config, "secret", return_value=TOKEN)
        patch.start()
        self.addCleanup(patch.stop)
        self.now = NOW
        FakeHub(self, there)
        self.customer(cid, me={"github": "me"}, sources={"github": {"owner": "acme", "repos": repos}})
        result = self.run_once(later, cid, sources={"github": github.collect}, **more)
        self.assertEqual((result["failed"], result["error"]), ([], ""))
        return sorted(i["thread"] for i in self.store(cid).items(math.inf)
                      if i["state"] != "closed" and i["part"] == "waiting_on_you")

    def test_a_github_question_is_listed_when_its_repository_is_new_to_the_source(self):
        # older than the overlap of an hour, so only a repository without a time of its own brings it back
        pull = gh_pull(comments=[gh_comment(ts=NOW - 3 * DAY, body="which date?")])
        there = {name: [pull] for name in ("webshop", "shop", "Webshop", "api")}
        for cid, repos, threads in (("renamed", ["shop"], ["acme/shop#7"]),
                                    ("capital", ["Webshop"], ["acme/Webshop#7"]),
                                    ("added", ["webshop", "api"], ["acme/api#7", "acme/webshop#7"])):
            self.assertEqual(self.hub_run(cid, 0, there, ["webshop"]), ["acme/webshop#7"], cid)
            for later in (3600, 7200):
                self.assertEqual(self.hub_run(cid, later, there, repos), threads, cid)

    def test_a_github_comment_is_not_judged_after_its_thread_is_gone(self):
        def no_answer(*_):
            raise judge.JudgeError("no time", 0.0)
        pull = gh_pull(comments=[gh_comment(body="which date?")])
        for cid, there, repos in (("removed", {"api": []}, ["api"]), ("deleted", {"webshop": []}, ["webshop"])):
            self.hub_run(cid, 0, {"webshop": [pull]}, ["webshop"], ask=no_answer)
            self.assertEqual(len(self.store(cid).unjudged()), 1, cid)
            for later in (3600, 7200):
                self.assertEqual(self.hub_run(cid, later, there, repos), [], cid)
            self.assertEqual((self.asked, self.store(cid).unjudged()), ([], []), cid)

    def test_run_counts_old_items_apart(self):
        s = self.store()
        records = [rec("m1", "t1", self.now - 15 * DAY), rec("m2", "t2", self.now - 60)]
        for r in records:
            s.put(r)
            s.add_item("waiting_on_you", "Anna asks", r["thread"], [r])
        s.mark_judged(records)
        result = self.run_once()
        self.assertEqual((result["error"], result["waiting"], result["waiting_old"]), ("", 1, 1))

    def test_collected_records_reach_the_list(self):
        self.found["jira"] = [ticket(ts=self.now), rec("SHOP-142/comment/1", "SHOP-142", self.now, source="jira")]
        self.found["gitlab"] = [mr(), rec("shop!7/note/1", "shop!7", source="gitlab", kind="reply", mine=True)]
        self.meta["gitlab"] = {"some_list": [1]}
        result = self.run_once()
        self.assertEqual({k: result[k] for k in ("error", "judge_error", "failed", "new", "judged", "left", "waiting", "news")},
                         {"error": "", "judge_error": "", "failed": [], "new": 4, "judged": 1, "left": 0, "waiting": 1,
                          "news": 0})
        self.assertEqual([(i["part"], i["thread"]) for i in self.live()],
                         [("to_do", "SHOP-142"), ("waiting_on_them", "shop!7"), ("waiting_on_you", "SHOP-142")])
        s = self.store()
        self.assertEqual(s.record("gitlab", "shop!7/note/1")["kind"], "reply")
        self.assertEqual(s.meta("some_list"), [1])
        row, = s.db.execute("SELECT data FROM runs")
        self.assertEqual(json.loads(row["data"]), result)
        # an answer is seen before the judge runs, and a second run judges nothing again
        self.found["jira"] = [rec("SHOP-142/comment/2", "SHOP-142", self.now + 5, source="jira", kind="reply", mine=True)]
        result = self.run_once(60)
        self.assertEqual((result["waiting"], result["judged"], len(self.asked)), (0, 0, 1))
        self.assertEqual(self.seen["jira"], (str(self.now), ["SHOP-142"]))
        self.assertEqual(self.seen["gitlab"][1], ["shop!7"])

    # one thread in each source, and what all its messages have
    THREADS = (("slack", "D1", {}), ("jira", "SHOP-142", {}), ("gitlab", "shop!7", {"data": {"discussion": "d0"}}),
               ("azure", "web PR 7", {"data": {"discussion": "1"}}), ("devcenter", "1/x", {}))

    def talk(self, source, thread, more, **settings):
        """A new customer with this source only. Returns a function that adds a message to what it collects."""
        self.cid = "c%d" % len(list(self.base.iterdir()))
        self.customer(self.cid, me={source: 1}, sources={source: {}}, **settings)
        self.found = {source: []}

        def say(key, ts, text, **own):
            self.found[source].append(rec(key, thread, self.now + ts, source=source, text=text, **{**more, **own}))
        return say

    def questions(self, customer, payload, budget):
        """A PM that lists every question of someone else."""
        self.asked.append([m["text"] for m in payload["new"]])
        return {"records": [{"record": m["record"], "summary": m["text"],
                             "part": "waiting_on_you" if "?" in m["text"] and not m["mine"] else "nothing"}
                            for m in payload["new"]]}, 0.01

    def open_after(self, days):
        """What is on the list after the run of that day, and how many wait on me by its result."""
        result = self.run_once(days * DAY, self.cid, ask=self.questions)
        self.assertEqual((result["error"], result["failed"]), ("", []))
        listed = [i["summary"] for i in self.store(self.cid).items(math.inf) if i["state"] != "closed"]
        self.assertEqual(result["waiting"], len(listed))
        return listed

    def test_message_the_pm_had_read_closes_nothing(self):
        for source, thread, more in self.THREADS:
            with self.subTest(source):
                say = self.talk(source, thread, more)
                say("m1", -7200, "Can you approve the budget?")
                say("m2", -3600, "lunch at 12?", mine=True)
                for day in range(3):
                    self.assertEqual(self.open_after(day), ["Can you approve the budget?"], day)
                self.found[source][1]["text"] = "lunch at one?"         # edited, which is no answer either
                for day in (3, 4):
                    self.assertEqual(self.open_after(day), ["Can you approve the budget?"], day)

    def test_reply_the_pm_forgot_to_judge_closes_nothing(self):
        say = self.talk(*self.THREADS[0])
        say("m1", -7200, "Can you approve the budget?")
        say("m2", -3600, "lunch at 12?", mine=True)

        def forgets(customer, payload, budget):
            answer, cost = self.questions(customer, payload, budget)
            return {"records": [a for a, m in zip(answer["records"], payload["new"]) if not m["mine"]]}, cost
        self.assertEqual(self.run_once(cid=self.cid, ask=forgets)["left"], 1)
        for day in (1, 2):
            self.assertEqual(self.open_after(day), ["Can you approve the budget?"], day)

    def test_reply_not_judged_yet_still_closes(self):
        """Not judged by any call of that check. What a later call of the same check read closes nothing."""
        for source, thread, more in self.THREADS:
            for wrong, closes in (("budget", True), ("failed call", True), (None, False)):
                with self.subTest(source, wrong=wrong):
                    say = self.talk(source, thread, more, budget_usd=0.02 if wrong == "budget" else 0.5)
                    say("m1", -7200, "Can you approve the budget?")
                    say("m2", -3600, "Approved", mine=True)

                    def ask(customer, payload, budget):
                        if wrong and payload["new"][0]["mine"]:
                            raise judge.JudgeError("Claude reported an error", 0.01)
                        return self.questions(customer, payload, budget)
                    with mock.patch.object(judge, "MESSAGES", 1):
                        self.assertEqual(self.run_once(cid=self.cid, ask=ask)["left"], 1 if wrong else 0)
                        for day in (1, 2):
                            self.assertEqual(self.open_after(day), [] if closes else ["Can you approve the budget?"], day)
                        say("m3", 3 * DAY - 60, "Really", mine=True)
                        self.assertEqual(self.open_after(3), [])

    def test_long_chat_keeps_its_questions(self):
        """100 messages take three calls. Every message of someone else is a question, so each place has its turn."""
        for first in range(5):              # every fifth message is mine
            with self.subTest(first=first):
                say = self.talk(*self.THREADS[0])
                for n in range(100):
                    mine = n % 5 == first
                    say("m%d" % n, (n - 101) * 3600, "message %d%s" % (n, "" if mine else "?"), mine=mine)
                del self.asked[:]
                asked = self.open_after(0)
                self.assertEqual((len(self.asked), len(asked)), (3, 80))
                self.assertEqual(self.open_after(0.1), asked)           # a second check on the same day
                self.assertEqual(self.open_after(1), asked)
                say("new", 2 * DAY - 60, "all done", mine=True)
                self.assertEqual(self.open_after(2), [])

    def test_question_asked_again_is_not_closed_by_a_later_call(self):
        say = self.talk(*self.THREADS[0])
        say("m1", -7200, "Can you approve the budget?")
        self.open_after(0)
        self.found["slack"][0]["text"] = "Can you approve the new budget?"          # read before, so nothing new in that call
        say("m2", DAY - 60, "lunch at 12?", mine=True)
        with mock.patch.object(judge, "MESSAGES", 1):
            for day in (1, 2):
                self.assertEqual(self.open_after(day), ["Can you approve the new budget?"], day)

    def test_stopped_check_does_not_share_its_number(self):
        say = self.talk(*self.THREADS[0])
        say("m1", -7200, "Can you approve the budget?")
        with mock.patch.object(store.Store, "mark_judged", side_effect=RuntimeError), mock.patch.object(judge, "MESSAGES", 1):
            self.assertIn("RuntimeError", self.run_once(cid=self.cid, ask=self.questions)["error"])
        s = self.store(self.cid)
        numbers = [s.start_check(), self.store(self.cid).start_check()]
        self.assertEqual(numbers, [2, 3])

    def test_threaded_answer_closes_whichever_thread_was_judged_first(self):
        """The call about a chat does not hold the threads under it, so the PM had not read that answer."""
        for more_in_chat in (False, True):          # the thread with the newest message is judged first
            with self.subTest(more_in_chat=more_in_chat), mock.patch.object(judge, "CALLS", 1):
                say = self.talk(*self.THREADS[0])
                say("D1:1", -7200, "lunch?")
                self.found["slack"].append(rec("D1:2", "D1:1", self.now - 3600, text="yes", mine=True))
                if more_in_chat:
                    say("D1:3", -60, "see you there")
                del self.asked[:]
                self.assertEqual(self.open_after(0), ["lunch?"])
                self.assertEqual(self.asked[0] == ["yes"], not more_in_chat)
                self.assertEqual(self.open_after(1), [])

    def test_new_reply_closes_the_next_day(self):
        for source, thread, more in self.THREADS:
            with self.subTest(source):
                say = self.talk(source, thread, more)
                say("m1", -7200, "Can you approve the budget?")
                say("m2", -3600, "good question, will look", mine=True)
                self.assertEqual(self.open_after(0), ["Can you approve the budget?"])
                say("m3", DAY - 60, "Approved", mine=True)
                self.assertEqual(self.open_after(1), [])
                self.found[source][0]["text"] = "Can you approve the new budget?"       # asked again
                for day in (2, 3):
                    self.assertEqual(self.open_after(day), ["Can you approve the new budget?"], day)
                say("m4", 4 * DAY - 60, "That too", mine=True)
                self.assertEqual(self.open_after(4), [])

    def test_only_a_later_run_calls_a_ticket_new(self):
        self.found["jira"] = [ticket(created=self.now)]
        self.assertEqual(self.run_once()["news"], 0)
        self.found["jira"] = [ticket("SHOP-143", created=self.now)]
        self.assertEqual(self.run_once(60)["news"], 1)

    def test_one_failing_source_does_not_stop_the_others(self):
        self.found["gitlab"] = [mr()]
        for wrong, said in ((http.SourceError("Jira refused the login (401)"), "Jira refused the login (401)"),
                            (RuntimeError("secret plan"), "jira failed (RuntimeError)")):
            self.found["jira"] = wrong
            result = self.run_once()
            self.assertEqual((result["error"], result["failed"]), ("", ["jira"]))
            sources = self.store().sources()
            self.assertEqual((sources["jira"]["error"], sources["jira"]["failed_since"]), (said, self.now))
            self.assertEqual((sources["gitlab"]["error"], sources["gitlab"]["ok_at"]), ("", self.now))
            self.assertEqual([i["thread"] for i in self.live()], ["shop!7"])

    def test_failed_source_keeps_its_position_and_items(self):
        self.found["jira"] = [ticket()]
        self.run_once()
        self.found["jira"] = http.SourceError("Jira could not be reached")
        self.run_once(60)
        self.run_once(120)
        source = self.store().sources()["jira"]
        self.assertEqual((source["position"], source["ok_at"], source["failed_since"]), (str(self.now), self.now, self.now + 60))
        self.assertEqual([i["thread"] for i in self.live()], ["SHOP-142"])

    def test_one_bad_record_stops_only_its_source(self):
        bad = rec("shop!7/note/1", "shop!7", source="gitlab", data={"x": {1, 2}})      # a set is not JSON
        self.found.update(jira=[ticket(), rec("SHOP-142/comment/1", "SHOP-142", source="jira")], gitlab=[mr(), bad],
                          boards=[board_row(status="Done")])
        for later in (0, 60):
            result = self.run_once(later)
            self.assertEqual((result["error"], result["failed"], result["no_source"], result["left"]),
                             ("", ["gitlab"], False, 0))
        self.assertEqual((result["waiting"], result["waiting_old"]), (0, 1))      # the judge went on; its message is old
        sources = self.store().sources()
        self.assertEqual(sources["gitlab"], {"ok_at": None, "position": "", "failed_since": self.now,
                                             "error": "gitlab could not be saved (TypeError)"})
        self.assertEqual(sources["jira"]["ok_at"], self.now + 60)
        self.assertEqual(self.seen["gitlab"][0], "")
        # not saved is failed, also for the comparison with the boards and for no_source
        self.store().db.execute("UPDATE items SET state = 'closed' WHERE thread LIKE '%board.md%'")
        self.found.update(jira=[ticket(), dict(bad, source="jira")], boards=[board_row(status="Closed")])
        result = self.run_once(120)
        self.assertEqual((result["failed"], result["no_source"]), (["jira", "gitlab"], True))
        self.assertEqual([i for i in self.live() if i["source"] == "boards"], [])

    def test_source_is_saved_whole_or_not_at_all(self):
        self.found["jira"] = [ticket()]
        self.run_once()
        finished = [ticket(status="Done", category="done"),
                    rec("SHOP-142/comment/1", "SHOP-142", self.now, source="jira")]
        self.found["jira"] = [ticket("SHOP-141", x={1, 2})] + finished              # a set is not JSON
        self.assertEqual(self.run_once(60)["failed"], ["jira"])
        s = self.store()
        self.assertIsNone(s.record("jira", "SHOP-142/comment/1"))
        self.assertEqual([i["part"] for i in self.live()], ["to_do"])
        self.found["jira"] = finished
        for later in (120, 180):        # what is asked on a ticket that is finished stays
            self.run_once(later)
            self.assertEqual([i["part"] for i in self.live()], ["waiting_on_you"])

    def test_locked_folder_is_an_error_not_a_crash(self):
        folder = self.base / "acme"
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        self.assertIn("PermissionError", self.run_once()["error"])

    def test_run_says_when_no_configured_source_worked(self):
        self.found["jira"] = self.found["gitlab"] = http.SourceError("could not be reached")
        for later in (0, 900):                      # the boards are on this computer, so they do not count
            result = self.run_once(later)
            self.assertEqual((result["error"], result["no_source"], result["failed"]), ("", True, ["jira", "gitlab"]))
            shown = self.store().sources()
            self.assertEqual([(shown[n]["error"], shown[n]["failed_since"]) for n in ("jira", "gitlab")],
                             [("could not be reached", self.now)] * 2)
        self.found["gitlab"] = []
        self.assertFalse(self.run_once(1800)["no_source"])
        self.customer("globex")                     # nothing configured: only the boards
        self.assertFalse(self.run_once(cid="globex")["no_source"])
        self.found["boards"] = http.SourceError("cannot read the folder /w/globex")
        self.assertTrue(self.run_once(cid="globex")["no_source"])

    def test_configured_source_that_does_not_exist_is_an_error_of_that_source(self):
        self.customer(sources={"chat": {}, "gitlab": {}})
        self.found["gitlab"] = [mr()]
        self.assertEqual(self.run_once()["failed"], ["chat"])
        self.assertIn("chat", self.store().sources()["chat"]["error"])
        self.assertNotIn("jira", self.seen)         # exists, but this customer does not have it
        self.assertEqual(len(self.live()), 1)

    def test_board_difference_appears_once_and_goes_away(self):
        done = ticket(status="Done", category="done", assignee="ben-1")
        self.found.update(boards=[board_row()], jira=[done])
        self.run_once()
        item, = self.live()
        self.assertEqual((item["part"], item["summary"], item["thread"], item["link"]),
                         ("news", "SHOP-142: Done in Jira, In Progress on the board", "/w/acme/board.md#SHOP-142",
                          done["link"]))
        self.found["jira"] = []                     # compared with the store, not only with this run
        self.run_once(60)
        self.assertEqual([i["id"] for i in self.live()], [item["id"]])
        self.found["boards"] = [board_row(status="Done")]
        self.run_once(120)
        self.assertEqual([(i["id"], i["state"], i["closed_by"]) for i in self.store().items(self.now)],
                         [(item["id"], "closed", "rule")])
        self.found["boards"] = [board_row()]        # it differs again: that is new
        self.run_once(180)
        self.assertEqual(len(self.live()), 1)

    def test_half_an_emoji_on_a_board_is_saved(self):
        self.found.update(boards=[board_row(status="Doing \ud83d")], jira=[ticket(status="Done", category="done")])
        for later in (0, 60):
            self.assertEqual(self.run_once(later)["error"], "")
            self.assertEqual([i["summary"] for i in self.live()], ["SHOP-142: Done in Jira, Doing ? on the board"])

    def test_expired_board_difference_returns_only_when_it_changes(self):
        self.found.update(boards=[board_row()], jira=[ticket(status="Done", category="done")])
        self.run_once()
        self.assertEqual(len(self.live()), 1)
        for later in (8 * DAY, 8 * DAY + 60):
            self.run_once(later)
            self.assertEqual(self.live(), [])
        self.found["boards"] = [board_row(status="In review")]
        with mock.patch.object(rules, "expire_news"):       # the run is 8 days ahead of the clock of the store
            self.run_once(8 * DAY + 120)
        self.assertEqual([i["summary"] for i in self.live()], ["SHOP-142: Done in Jira, In review on the board"])

    def test_board_that_cannot_be_read_or_compared_keeps_its_items(self):
        self.found.update(boards=[board_row()], jira=[ticket(status="Done", category="done")])
        self.run_once()
        self.found["boards"] = []
        self.meta["boards"] = {"board_problems": [{"path": "/w/acme/board.md", "error": "cannot read the board"}]}
        self.run_once(60)
        self.assertEqual(len(self.live()), 1)
        self.assertEqual(self.store().meta("board_problems"), self.meta["boards"]["board_problems"])
        self.found["boards"] = http.SourceError("cannot read the folder /w/acme")
        self.run_once(120)
        self.assertEqual(len(self.live()), 1)
        self.found.update(boards=[board_row(status="Done")], jira=http.SourceError("Jira could not be reached"))
        self.run_once(180)
        self.assertEqual(len(self.live()), 1)

    def test_jira_is_asked_for_the_tickets_of_the_boards(self):
        self.found["jira"] = [ticket("SHOP-3", assignee="ben-1")]
        self.run_once()
        # SHOP-3 was open when it was last read: asked again before the board is called different
        self.found.update(boards=[board_row("SHOP-1"), board_row("SHOP-2", "Done"), board_row("SHOP-3", "Done")],
                          jira=[ticket("SHOP-3", assignee="ben-1", status="Done", category="done")])
        self.run_once(60)
        self.assertEqual(self.seen["jira"][1], ["SHOP-1", "SHOP-3"])
        self.assertEqual(self.live(), [])

    def test_second_run_at_the_same_time_stops(self):
        inner = []

        def slow(customer, position, now, known=()):
            inner.append(self.run_once())
            return [], "", {}
        self.assertEqual(self.run_once(sources={"boards": slow})["error"], "")
        self.assertEqual(inner[0]["error"], "already running")
        self.assertEqual(self.seen, {})
        self.assertEqual(self.run_once()["error"], "")          # and the lock is free again

    def test_looking_at_the_lock_changes_nothing(self):
        cfg = config.load("acme", self.base)
        self.assertFalse(run.going_on(cfg))
        self.assertFalse(run.going_on({"dir": self.base / "globex"}))
        self.assertEqual((sorted(p.name for p in self.base.iterdir()), [p.name for p in cfg["dir"].iterdir()]), (["acme"], ["customer.json"]))
        seen = []
        self.run_once(sources={"boards": lambda *a: seen.append(run.going_on(cfg)) or ([], "", {})})
        self.assertEqual((seen, run.going_on(cfg)), ([True], False))
        self.assertEqual(self.run_once()["error"], "")

    def test_run_opens_only_its_own_database(self):
        self.customer("globex")
        self.store("globex").close()

        def folder():
            return {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in (self.base / "globex").iterdir()}
        before, opened, real = folder(), [], store.Store.__init__

        def init(s, customer):
            opened.append(customer["id"])
            real(s, customer)
        self.found["jira"] = [ticket()]
        with mock.patch.object(store.Store, "__init__", init):
            self.assertEqual(self.run_once()["error"], "")
        self.assertEqual((folder(), opened), (before, ["acme"]))
        self.assertEqual((self.base / "acme" / "run.lock").stat().st_mode & 0o777, 0o600)

    def test_crash_is_a_result_without_message_text(self):
        self.found["jira"] = [ticket()]
        with mock.patch.object(rules, "own_replies", side_effect=KeyError("secret plan")):
            result = self.run_once()
        self.assertTrue(result["error"].startswith("the run failed (KeyError"), result)
        self.assertNotIn("secret plan", json.dumps(result))
        self.assertEqual([i["thread"] for i in self.live()], ["SHOP-142"])      # what was saved stays
        self.assertEqual(self.run_once()["error"], "")
        self.assertIn("name is missing", run.run("acme", self.customer(name="").parent)["error"])

    def command(self, claude, *start):
        """(exit code, output) of `python3 -m pm.run acme` with the short PATH launchd gives, and one message to judge."""
        self.customer(folders=[str(self.base)])
        s = self.store()
        s.put(rec(text="secret plan"))
        s.close()
        home = self.base / "home"
        (home / ".local" / "bin").mkdir(parents=True)
        cmd = home / ".local" / "bin" / "claude"
        cmd.write_text("#!/bin/sh\n" + claude)
        cmd.chmod(0o755)
        done = subprocess.run([sys.executable, *(start or ("-m", "pm.run")), "acme", "--base", str(self.base)], capture_output=True,
                              text=True, timeout=60, start_new_session=True, cwd=str(Path(run.__file__).parent.parent),
                              env={"PATH": "/usr/bin:/bin", "HOME": str(home)})
        self.assertNotIn("secret plan", done.stdout + done.stderr)
        return done.returncode, done.stdout

    def test_command_finds_claude_outside_the_path(self):
        code, out = self.command('cat > /dev/null; echo \'{"is_error": false, "total_cost_usd": 0.007, '
                                 '"structured_output": {"records": [{"record": "r1", "part": "nothing"}]}}\'')
        result = json.loads(out)
        self.assertEqual((code, result["error"], result["judge_error"], result["judged"]), (0, "", "", 1))

    def test_backup_alarm_stops_claude_too(self):
        """The run ends itself when the office is gone."""
        started = time.monotonic()
        code, out = self.command('echo $$ > "%s/pid"; exec sleep 20' % self.base, "-c",
                                 "import sys; from pm import run; run.LIMIT = -57; run.main(sys.argv[1:])")
        self.assertEqual((code, out), (-signal.SIGKILL, ""))
        claude = int((self.base / "pid").read_text())
        with self.assertRaises(ProcessLookupError):
            while time.monotonic() - started < 15:
                os.kill(claude, 0)
                time.sleep(0.05)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(self.run_once()["error"], "")      # the lock is free, and the message is still there
        self.assertEqual(len(self.asked), 1)

    def test_missing_claude_is_a_clear_error(self):
        with mock.patch.dict(os.environ, {"PATH": "/nowhere"}):
            self.found["jira"] = [rec("SHOP-142/comment/1", "SHOP-142", source="jira")]
            result = self.run_once(ask=None)
        self.assertEqual((result["error"], result["left"]), ("", 1))
        self.assertIn("claude command was not found", result["judge_error"])


if __name__ == "__main__":
    unittest.main()
