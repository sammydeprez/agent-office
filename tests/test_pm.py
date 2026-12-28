"""Run with: python3 -m unittest tests.test_pm

Nothing here touches real data: every test works in a temporary folder with made-up customers,
and the Keychain command is a fake.
"""
import json
import os
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pm import config, store  # noqa: E402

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


class ConfigTest(CustomerTest):
    def test_load_fills_in_the_defaults(self):
        folder = self.customer()
        got = config.load("acme", self.base)
        self.assertEqual(got, {"id": "acme", "dir": folder, "name": "Acme", "folders": ["/w/acme"], "level": "read",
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
                    {"run_at": "25:00"}, {"model": ""}, {"budget_usd": "1"}, {"budget_usd": 0}):
            self.customer(**bad)
            with self.assertRaises(config.ConfigError, msg=str(bad)):
                config.load("acme", self.base)

    def test_customers_lists_only_valid_ones_by_name(self):
        self.customer("globex", name="Alpha")
        self.customer("acme", name="Beta")
        self.customer("broken", level="act")
        self.assertEqual([c["id"] for c in config.customers(self.base)], ["globex", "acme"])
        self.assertEqual(config.customers(self.base / "missing"), [])


class SecretTest(CustomerTest):
    def security(self, script):
        """A fake `security` command, first on the PATH."""
        cmd = self.base / "security"
        cmd.write_text("#!/bin/sh\n" + script + "\n")
        cmd.chmod(0o700)
        patch = mock.patch.dict(os.environ, {"PATH": str(self.base) + os.pathsep + "/usr/bin:/bin"})
        patch.start()
        self.addCleanup(patch.stop)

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

    def test_empty_secret_is_an_error(self):
        self.security("echo")
        with self.assertRaisesRegex(config.ConfigError, "empty"):
            config.secret("acme", "jira")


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
        self.assertEqual(self.s.items(300.0), [{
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
        i = self.add(rec())
        self.assertTrue(self.s.act(i, action))
        self.assertEqual(self.add(rec("m0", ts=90.0), summary="Old news"), i)
        self.assertEqual((self.row(i)["state"], self.row(i)["summary"]), (action, "Anna asks"))
        self.assertEqual(self.s.items(time.time()), [])
        later = time.time() + 60
        self.assertEqual(self.add(rec("m2", ts=later), summary="Anna asks again"), i)
        item, = self.s.items(later)
        self.assertEqual((item["state"], item["summary"], item["closed_by"], item["closed_at"], item["ts"]),
                         ("open", "Anna asks again", "", None, later))

    def test_done_item_returns_only_on_new_activity(self):
        self.returns_only_on_new_activity("done")

    def test_not_mine_behaves_like_done(self):
        self.returns_only_on_new_activity("not_mine")

    def test_my_own_newer_message_leaves_the_done_item_closed(self):
        i = self.add(rec())
        self.s.act(i, "done")
        new = self.add(rec("m2", ts=time.time() + 60, mine=True), part="to_do", summary="You promised a date")
        self.assertNotEqual(new, i)
        self.assertEqual(self.row(i)["state"], "done")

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


if __name__ == "__main__":
    unittest.main()
