"""How long the agents themselves worked, per customer. Made-up logs in a temporary folder only."""
import calendar
import contextlib
import csv
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hours  # noqa: E402
import server  # noqa: E402
import stats  # noqa: E402
from pm import config as pm_config  # noqa: E402

DAY = time.mktime((2026, 3, 10, 10, 0, 0, 0, 0, -1))          # ten in the morning, local time
SECRET = "words-that-must-never-be-kept"


def stamp(at):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(at)) + ".%03dZ" % round(at % 1 * 1000)


class Log:
    """One made-up transcript of Claude Code. Times are seconds after DAY."""
    n = 0

    def __init__(self, cwd, sidechain=False):
        self.cwd, self.lines, self.sidechain = str(cwd), [], sidechain

    def add(self, at, kind, **more):
        Log.n += 1
        self.lines.append({"type": kind, "timestamp": stamp(DAY + at), "uuid": f"u{Log.n}", "cwd": self.cwd, "sessionId": "s",
                           "isSidechain": self.sidechain, **more})
        return self

    def msg(self, at, text=SECRET, who="human", **more):
        return self.add(at, "user", message={"role": "user", "content": text}, origin={"kind": who} if who else None, **more)

    def says(self, at, mid=None, model="claude-x", tool=None, out=10, stop=None, **usage):
        Log.n += 1
        mid = mid or f"m{Log.n}"
        content = [{"type": "tool_use", "id": "t" + mid, "name": tool[0], "input": tool[1]}] if tool else [{"type": "text", "text": SECRET}]
        return self.add(at, "assistant", message={"id": mid, "model": model, "content": content, "stop_reason": stop or ("tool_use" if tool else "end_turn"),
                                                  "usage": {"input_tokens": 1, "output_tokens": out, **usage}})

    def result(self, at, **more):
        tid = next(b["id"] for line in reversed(self.lines) if line["type"] == "assistant" for b in line["message"]["content"] if b.get("id"))
        return self.add(at, "user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": SECRET}]},
                        toolUseResult={"x": 1}, **more)

    def run(self, start, name="Bash", seconds=20, command="make " + SECRET, mid=None, **more):
        """The model thinks for 10 seconds, then a tool runs."""
        self.says(start + 10, tool=(name, {"command": command}), mid=mid)
        return self.result(start + 10 + seconds, **more)

    def text(self):
        return "".join(json.dumps(line) + "\n" for line in self.lines)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.claude, self.codex, self.store = (self.tmp / n for n in ("Work", "projects", "codex", "hours"))
        for repo in ("C-Acme/shop", "C-Globex/portal", "Own/tool"):
            (self.root / repo / ".git").mkdir(parents=True)
        (self.root / "C-Acme" / "shop" / ".agent-work" / "tickets" / "SHOP-142").mkdir(parents=True)
        self.configs = [{"id": "acme", "name": "Acme", "folders": [str(self.root / "C-Acme"), str(self.root / "worktrees")]},
                        {"id": "globex", "name": "Globex", "folders": [str(self.root / "C-Globex")]}]
        self.shop, self.portal = self.root / "C-Acme" / "shop", self.root / "C-Globex" / "portal"
        self.questions = self.tmp / "questions.jsonl"

    def write(self, name, log, meta=None):
        path = self.claude / "p" / (name + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(log.text() if isinstance(log, Log) else log)
        if meta:
            path.with_suffix(".meta.json").write_text(json.dumps(meta))
        return path

    def count(self, now=DAY + 86400, **more):
        return hours.count(self.store, self.root, self.configs, server.customer_of, claude=self.claude, codex=self.codex,
                           questions=self.questions, now=now, **more)

    def report(self, customer="acme", month="2026-03"):
        got = hours.report(self.store, month)
        return next((c for c in got["customers"] if c["customer"] == customer), None)

    def active(self, customer="acme"):
        row = self.report(customer)
        return round(row["active"]) if row else 0

    def rows(self):
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            return sorted(db.execute("select * from rows").fetchall())


class ActiveTest(Case):
    def test_a_turn_counts_from_step_to_step_and_the_wait_for_a_message_does_not(self):
        log = Log(self.shop).msg(0).run(0).says(35)                  # 10 model + 20 tool + 5 model
        log.msg(3600, who="peer").says(3603, out=7)                   # the hour before the report of another agent
        self.write("a", log)
        self.count()
        row = self.report()
        self.assertEqual([round(row[k]) for k in ("active", "model", "tool", "clock")], [38, 18, 20, 38])

    def test_what_is_not_active(self):
        # each: the 10 seconds of the model before the call, and what of the 600 seconds after it counts
        for name, command, more, tool_seconds in (
                ("AskUserQuestion", "", {}, 0),
                ("ExitPlanMode", "", {}, 0),
                ("Agent", "", {}, 0),
                ("TaskOutput", "", {}, 0),
                ("Bash", "make", {"permissionDecision": {"decision": "accept", "source": "user_temporary"}}, 0),
                ("Bash", "make", {"toolDenialKind": "user-rejected"}, 0),
                ("Bash", "hc wait bo", {}, 0),
                ("Bash", "cd /x && timeout 600 hc wait bo", {}, 0),
                ("Bash", "until grep -q done log; do sleep 5; done", {}, 0),
                ("Bash", "gh run watch 12", {}, 0),
                ("Bash", "for i in $(seq 60); do gh pr view 1 && break; sleep 10; done", {}, 0),
                ("Bash", "cd /x && timeout 300 bash -c 'until grep -q done log; do sleep 5; done'", {}, 0),
                ("Bash", "make; while true\ndo\n  check\n  sleep 5\ndone", {}, 0),
                ("Bash", "for f in *.py; do wc $f; done; sleep 540", {}, 60),
                ("Bash", "while true; do for x in a b; do echo $x; done; sleep 30; done", {}, 0),
                ("Bash", "until ok\ndo\n  for f in a; do\n    wc $f\n  done\n  sleep 5\ndone", {}, 0),
                ("Bash", "for a in 1; do for b in 2; do :; done done; sleep 540", {}, 60),
                ("Bash", "sleep 540 && tail log", {}, 60),
                ("Bash", "sleep 9m", {}, 60),
                ("Bash", "make a & make b & wait", {}, 600),          # its own two jobs are work
                ("Bash", "grep -rn 'hc wait' .", {}, 600),
                ("Bash", "make", {"permissionDecision": {"decision": "accept", "source": "config"}}, 600)):
            with self.subTest(name=name, command=command, more=more):
                shutil.rmtree(self.store, True)
                self.write("a", Log(self.shop).msg(0).run(0, name=name, seconds=600, command=command, **more))
                self.count()
                self.assertEqual(self.active(), 10 + tool_seconds)

    def test_a_prompt_of_the_office_takes_out_only_the_step_it_is_tied_to(self):
        # two sessions in one folder, each 10 s of model and a step of 600 s, and one prompt that the office kept:
        # (the second command, the prompt, active, unsure)
        same, other = "deploy --to production", "run the long checks"
        on_screen = "Bash command\n  \u2502 deploy --to pro\u2502duction\n 1. Yes"
        hook = {"viewOnly": True, "address": "a", "screen": "Claude needs your permission to use Bash"}
        for name, second, prompt, active, unsure in (
                ("no session, the command fits one step", other, {"address": "t1", "screen": on_screen}, 620, 1),
                ("no session, it fits two", same, {"address": "t1", "screen": on_screen}, 1220, 2),
                ("no session, no command", other, {"address": "t1", "screen": "Do you want to proceed?"}, 1220, 2),
                ("the session decides", other, hook, 620, 0),
                ("the session decides, the command is the same", same, {**hook, "screen": on_screen}, 620, 0),
                ("the session decides, wherever it was then", same, {**hook, "cwd": str(self.portal)}, 620, 0),
                ("another session", same, {**hook, "address": "z", "screen": on_screen}, 1220, 0),
                ("no session, another folder", other, {"address": "t1", "screen": on_screen, "cwd": str(self.portal)}, 1220, 0)):
            with self.subTest(name):
                shutil.rmtree(self.store, True)
                self.write("a", Log(self.shop).msg(0).run(0, seconds=600, command=same))
                self.write("b", Log(self.shop).msg(0).run(0, seconds=600, command=second))
                self.questions.write_text(json.dumps({"kind": "blocked", "status": "answered", "cwd": str(self.shop),
                                                      "askedAt": DAY + 12, "answeredAt": DAY + 512, **prompt}) + "\n")
                self.count()
                self.assertEqual((self.active(), self.report()["unsure"]), (active, unsure))
        # one that fits in the log, answered by hand there: the other step is not the one that was asked about either
        shutil.rmtree(self.store, True)
        self.write("b", Log(self.shop).msg(0).run(0, seconds=600, command=same,
                                                  permissionDecision={"decision": "accept", "source": "user_temporary"}))
        self.questions.write_text(json.dumps({"kind": "blocked", "status": "answered", "cwd": str(self.shop), "address": "t1",
                                              "screen": on_screen, "askedAt": DAY + 12, "answeredAt": DAY + 512}) + "\n")
        self.count()
        self.assertEqual(self.active(), 10 + 610)
        # the second step that fits is written after the first count: then neither is sure, and the first comes back
        shutil.rmtree(self.store, True)
        (self.claude / "p" / "b.jsonl").unlink()
        self.count()
        self.assertEqual((self.active(), self.report()["agents"][0]["runs"]), (10, 1))
        self.write("b", Log(self.shop).msg(0).run(0, seconds=600, command=same))
        self.count()
        self.count()
        self.assertEqual((self.active(), round(self.report()["clock"]), self.report()["unsure"]), (1220, 610, 2))

    def test_a_session_that_broke_off(self):
        log = Log(self.shop).msg(0).says(10, stop="tool_use").says(7210)               # two hours without a word
        log.msg(8000, who=None, isCompactSummary=True)
        log.add(10000, "attachment", attachment={"type": "session_context"}).says(10004)    # taken up again half an hour later
        log.add(10005, "assistant", message={"id": "x", "model": "<synthetic>", "content": []}).says(10105)
        log.msg(11000).says(11001).says(11200)                                         # a turn that ended, and no message
        log.msg(12000).add(12100, "system", subtype="api_error", retryInMs=50000).says(12160)      # waiting to try again
        self.write("a", log)
        self.count()
        row = self.report()
        self.assertEqual((self.active(), row["leftOut"]), (10 + 4 + 1 + 10, 1))

    def test_a_tool_step_over_15_minutes_counts_15_and_is_flagged(self):
        self.write("a", Log(self.shop).msg(0).run(0, seconds=3000))
        self.count()
        self.assertEqual((self.active(), self.report()["capped"]), (10 + 900, 1))


class OnceTest(Case):
    def test_a_step_and_a_message_id_count_once(self):
        log = Log(self.shop).msg(0).says(10, mid="same", stop="tool_use", out=50).says(12, mid="same", out=50)
        self.write("a", log)
        self.write("b", log)                                          # a resumed or forked session
        self.count()
        row = self.report()
        self.assertEqual((self.active(), row["agents"][0]["output"], row["agents"][0]["runs"]), (12, 50, 1))

    def test_agents_side_by_side_make_one_clock_hour(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.write("s/subagents/agent-1", Log(self.shop, True).msg(5, who="coordinator").run(5),
                   {"agentType": "builder", "description": "Build SHOP-142"})
        self.count()
        row = self.report()
        self.assertEqual((round(row["active"]), round(row["clock"])), (60, 35))
        self.assertEqual(sorted((a["role"], round(a["active"])) for a in row["agents"]), [("builder", 30), ("main session", 30)])
        self.assertEqual(sorted((t["ticket"], round(t["active"])) for t in row["tickets"]), [("", 30), ("SHOP-142", 30)])

    def test_minutes_add_up_to_the_sum_as_shown(self):
        for n, ticket in enumerate(("SHOP-142", "", "")):             # three times 100 s: 5 minutes, not 3 x 2
            self.write(f"s/subagents/agent-{n}", Log(self.shop, True).msg(0, who="coordinator").run(0, seconds=90),
                       {"agentType": f"a{n}", "description": ticket})
        self.count()
        row = self.report()
        self.assertEqual((row["min"], row["modelMin"] + row["toolMin"], sum(a["min"] for a in row["agents"]),
                          sum(t["min"] for t in row["tickets"])), (5, 5, 5, 5))

    def test_midnight_splits_the_day(self):
        night = time.mktime((2026, 3, 11, 0, 0, 0, 0, 0, -1)) - DAY
        self.write("a", Log(self.shop).msg(night - 60).says(night + 40))
        self.count()
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            self.assertEqual(db.execute("select day, round(active) from rows where active > 0 order by day").fetchall(),
                             [("2026-03-10", 60), ("2026-03-11", 40)])

    def test_a_second_run_changes_nothing_and_new_lines_are_taken_in(self):
        log = Log(self.shop).msg(0).run(0)
        path = self.write("a", log)
        self.count()
        before = self.rows(), self.report()
        self.count()
        os.utime(path, (DAY, DAY))                                    # read again from the start of what is new
        self.count()
        self.assertEqual((self.rows(), self.report()), before)
        whole = Log.text(log.says(40))
        path.write_text(whole[:-20])                                  # a line still being written
        self.count()
        self.assertEqual(self.active(), 30)
        path.write_text(whole)
        self.count()
        self.assertEqual(self.active(), 40)

    def test_a_log_that_is_gone_takes_nothing_with_it(self):
        path = self.write("a", Log(self.shop).msg(0).run(0))
        self.count()
        path.unlink()
        self.count()
        self.assertEqual(self.active(), 30)
        self.write("a", Log(self.shop).msg(100).says(105))            # the name again, another content
        self.count()
        self.assertEqual(self.active(), 35)

    def test_a_log_written_anew_behind_the_same_start_is_read_again(self):
        log = Log(self.shop).msg(0).run(0)
        path = self.write("a", log)
        self.count()
        log.lines[1:] = []                                            # the first line stays, the rest is another and longer
        log.msg(100, "x" * 400).run(100).msg(200).run(200)
        path.write_text(log.text())
        self.count()
        self.assertEqual(self.active(), 30 + 30 + 30)
        again = path.with_suffix(".new")                              # another file under the same name, grown
        again.write_text(log.msg(300).run(300).text())
        again.replace(path)
        self.count()
        self.assertEqual(self.active(), 120)
        seen = path.stat()                                            # another file of the same size and time
        before, after = path.read_text().rsplit("\n", 2)[0], path.read_text().rsplit("\n", 2)[1]
        again.write_text(before + "\n" + after.replace('"uuid": "u', '"uuid": "v') + "\n")         # another last step
        os.utime(again, ns=(seen.st_atime_ns, seen.st_mtime_ns))
        again.replace(path)
        self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns), (seen.st_size, seen.st_mtime_ns))
        self.count()
        self.assertEqual(self.active(), 140)                          # its 20 seconds of the tool count, the rest once

    def test_a_crash_halfway_loses_and_doubles_nothing(self):
        for name, at in (("a", 0), ("b", 100), ("c", 200)):
            self.write(name, Log(self.shop).msg(at).run(at))
        real, calls = hours.Counter.save, []

        def breaks(counter, *args):
            calls.append(1)
            real(counter, *args)                                      # everything of the file is written, not yet committed
            if len(calls) == 2:
                raise KeyboardInterrupt
        with mock.patch.object(hours.Counter, "save", breaks), self.assertRaises(KeyboardInterrupt):
            self.count()
        got = hours.report(self.store, "2026-03")                     # the first count is not complete: no figures
        self.assertEqual((got["first"], got["customers"], got["problem"]["kind"], got["problem"]["at"]),
                         (True, [], "failed", DAY + 86400))
        self.assertEqual(len(hours.csv_text(self.store, "2026-03").splitlines()), 1)
        self.count()
        self.assertEqual((self.active(), round(self.report()["clock"]), self.report()["agents"][0]["runs"]), (90, 90, 3))
        got = hours.report(self.store, "2026-03")
        self.assertEqual((got["first"], got["problem"], got["running"]), (False, None, False))


class PlaceTest(Case):
    def test_the_folder_of_each_step_decides(self):
        log = Log(self.shop).msg(0).run(0)
        log.cwd = str(self.portal)
        log.run(100)
        log.cwd = "/somewhere/else"
        log.run(200)
        self.write("a", log)
        self.count()
        self.assertEqual([self.active("acme"), self.active("globex"), self.active("")], [30, 100, 100])
        self.assertEqual(self.report("acme")["tickets"][0]["repo"], "shop")

    def test_a_worktree_belongs_to_its_repo_and_its_ticket(self):
        # acme lists the shared folder of worktrees, yet the worktree of another repo is not theirs
        for name in ("tool-ui", "shop-SHOP-142"):
            (self.root / "worktrees" / name).mkdir(parents=True)
        self.write("a", Log(self.root / "worktrees" / "shop-SHOP-142").msg(0).run(0))
        self.write("b", Log(self.root / "worktrees" / "tool-ui").msg(100).run(100))
        self.count()
        self.assertEqual([self.active("acme"), self.active("Own")], [30, 30])
        self.assertEqual([(t["repo"], t["ticket"]) for t in self.report()["tickets"]], [("shop", "SHOP-142")])

    def test_a_ticket_from_the_first_brief_path(self):
        (self.root / "C-Acme" / "shop" / ".agent-work" / "tickets" / "SHOP-7").mkdir()
        brief = f"Build it, brief {self.shop}/.agent-work/tickets/SHOP-7/brief.md"
        self.write("s/subagents/agent-1", Log(self.shop, True).msg(0, brief, who="coordinator").run(0), {"agentType": "builder"})
        self.write("s/subagents/agent-2", Log(self.shop, True).msg(0, "no path", who="coordinator").run(0),
                   {"agentType": "builder", "description": "SHOP-142 and SHOP-9999"})
        self.write("c", Log(self.shop).msg(50, brief).run(50))                       # what you say to your own session names no ticket
        self.count()
        self.assertEqual(sorted(t["ticket"] for t in self.report()["tickets"]), ["", "SHOP-142", "SHOP-7"])
        # a ticket stays in its workspace, and one that is not there is none
        moved = Log(self.shop, True).msg(0, brief, who="coordinator")
        moved.cwd = str(self.portal)
        self.write("s/subagents/agent-3", moved.run(400), {"agentType": "builder"})
        self.write("s/subagents/agent-4", Log(self.portal, True).msg(0, "", who="coordinator").run(500),
                   {"agentType": "builder", "description": "like SHOP-142"})
        self.write("s/subagents/agent-5", Log(self.shop, True).msg(0, "see .agent-work/tickets/NOT-THERE/old.md", who="coordinator")
                   .run(600), {"agentType": "builder"})
        self.count()
        self.assertEqual([t["ticket"] for t in self.report("globex")["tickets"]], [""])
        self.assertNotIn("NOT-THERE", [t["ticket"] for t in self.report()["tickets"]])

    def test_a_ticket_goes_with_the_agent_through_its_customer(self):
        for folder in ("C-Acme/shop", "C-Acme/hub", "C-Globex/portal"):
            (self.root / folder / ".git").mkdir(parents=True, exist_ok=True)
            (self.root / folder / ".agent-work" / "tickets" / "SHIP-7").mkdir(parents=True)
        brief = f"Brief {self.shop}/.agent-work/tickets/SHOP-142/brief.md"

        def agent(n, text, description, *folders):
            log = Log(self.root / folders[0], True).msg(0, text, who="coordinator")
            for i, folder in enumerate(folders):
                log.cwd = str(self.root / folder)
                log.run(i * 30)
            self.write(f"s/subagents/agent-{n}", log, {"agentType": f"a{n}", "description": description})

        def tickets(customer):
            got = self.report(customer)
            return sorted((t["repo"], t["ticket"], round(t["active"])) for t in got["tickets"]) if got else []
        # the brief's ticket: in the folder above and a sister repo, never for another customer; the description is not asked
        agent(1, brief, "Build SHIP-7", "C-Acme", "C-Acme/hub", "C-Globex/portal")
        self.count()
        self.assertEqual(tickets("acme"), [("(workspace)", "SHOP-142", 30), ("hub", "SHOP-142", 30)])
        self.assertEqual(tickets("globex"), [("portal", "", 30)])
        shutil.rmtree(self.store)
        # a description alone: only a ticket that one workspace of the customer has
        agent(1, "no path", "Build SHIP-7 and SHOP-142", "C-Acme", "C-Globex")
        self.count()
        self.assertEqual(tickets("acme"), [("(workspace)", "SHOP-142", 30)])       # SHIP-7 is in two of theirs
        self.assertEqual(tickets("globex"), [("(workspace)", "SHIP-7", 30)])
        # a folder named with one plain word is not named by a description that only uses the word
        shutil.rmtree(self.store)
        (self.shop / ".agent-work" / "tickets" / "review").mkdir()
        agent(1, "no path", "review the diff", "C-Acme")
        self.count()
        self.assertEqual(tickets("acme"), [("(workspace)", "", 30)])


    def test_the_one_brief_of_an_agent_goes_before_the_folder_it_stands_in(self):
        for ticket in ("SHOP-7", "SHOP-8"):
            (self.shop / ".agent-work" / "tickets" / ticket).mkdir()
        brief = lambda *tickets: "Briefs: " + " ".join(f"{self.shop}/.agent-work/tickets/{t}/brief.md" for t in tickets)
        there, portal = self.root / "worktrees" / "shop-SHOP-142", self.root / "C-Globex" / "worktrees" / "portal-PORT-1"
        (self.portal / ".agent-work" / "tickets" / "PORT-1").mkdir(parents=True)
        for name, text, folders, tickets in (
                ("one", brief("SHOP-7"), (there,), {"SHOP-7": 30}),
                ("two: the folder", brief("SHOP-7", "SHOP-8"), (there,), {"SHOP-142": 30}),
                ("none: the folder", "no path", (there,), {"SHOP-142": 30}),
                ("for another customer the folder", brief("SHOP-7"), (there, portal), {"SHOP-7": 30, "PORT-1": 30})):
            with self.subTest(name):
                shutil.rmtree(self.store, True)
                log = Log(there, True).msg(0, text, who="coordinator")
                for n, folder in enumerate(folders):
                    log.cwd = str(folder)
                    log.run(n * 30)
                self.write("s/subagents/agent-1", log, {"agentType": "builder"})
                self.count()
                self.assertEqual({t["ticket"]: round(t["active"]) for c in hours.report(self.store, "2026-03")["customers"] for t in c["tickets"]}, tickets)

    def test_an_agent_with_one_ticket_gives_it_all_its_time_at_that_customer(self):
        (self.shop / ".agent-work" / "tickets" / "SHOP-7").mkdir()
        one, two = self.root / "worktrees" / "shop-SHOP-142", self.root / "worktrees" / "shop-SHOP-7"
        found = lambda: {t["ticket"]: round(t["active"]) for t in self.report()["tickets"]}
        log = Log(self.shop, True).msg(0, "no path", who="coordinator").run(0)
        path = self.write("s/subagents/agent-1", log, {"agentType": "builder"})
        self.count()
        self.assertEqual(found(), {"": 30})
        total = [round(x, 6) for x in self.sums()]
        for n, (folder, tickets) in enumerate(((one, {"SHOP-142": 60}), (self.shop, {"SHOP-142": 90}), (two, {"": 60, "SHOP-142": 30, "SHOP-7": 30}),
                                               (self.portal, {"": 60, "SHOP-142": 30, "SHOP-7": 30})), 1):
            log.cwd = str(folder)
            path.write_text(log.run(n * 30).text())                    # the log grows, over several counts
            self.count()
            self.assertEqual(found(), tickets)
        self.assertEqual([round(t["active"]) for t in self.report("globex")["tickets"]], [30])        # never another customer's
        self.count()
        self.assertEqual((found(), self.report()["agents"][0]["runs"]), (tickets, 1))
        self.assertGreater(self.sums()[0], total[0])
        # your own session works on many tickets: what it did outside them is not theirs
        shutil.rmtree(self.store)
        path.unlink()
        log = Log(self.shop).msg(0).run(0)
        log.cwd = str(one)
        self.write("a", log.run(30))
        self.count()
        self.assertEqual(found(), {"": 30, "SHOP-142": 30})

    def sums(self):
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            return db.execute("select sum(active), sum(input), sum(output) from rows").fetchone()


class TypedTest(Case):
    def test_only_what_he_typed_counts(self):
        log = Log(self.shop).msg(0).says(5).msg(20, "<hc from=\"bo\">done</hc>").says(25).msg(40, who="peer").says(45)
        log.add(46, "attachment", attachment={"type": "queued_command", "origin": {"kind": "human"}, "prompt": SECRET, "source_uuid": "q1"})
        self.write("a", log)
        agent = Log(self.shop).add(59, "agent-setting", agentSetting="builder").msg(59, "put in by the app", who=None, isMeta=True).msg(60, "Ticket 1, go").says(65).msg(80, "and this").says(85)
        self.write("b", agent)                                        # a session another agent started: its first message is the brief
        self.count()
        self.assertEqual(self.report()["typed"], 3)
        self.assertEqual(sorted(a["role"] for a in self.report()["agents"]), ["builder", "main session"])


class CodexTest(Case):
    def test_a_turn_of_codex(self):
        def line(at, kind, **payload):
            return json.dumps({"timestamp": stamp(DAY + at), "type": kind, "payload": payload}) + "\n"

        def call(at, cid, code, done):
            return line(at, "response_item", type="custom_tool_call", name="exec", call_id=cid, input=code) + \
                line(done, "response_item", type="custom_tool_call_output", call_id=cid, output=SECRET)
        text = line(0, "session_meta", session_id="c1", cwd=str(self.shop)) + line(0, "turn_context", cwd=str(self.shop), model="gpt-6.2-sol") \
            + line(0, "event_msg", type="task_started") + call(10, "1", 'exec_command({cmd:"make"})', 30) \
            + call(31, "2", 'exec_command({cmd:"hc wait bo"})', 500) + line(505, "response_item", type="reasoning", id="r1") \
            + line(505, "token_usage_record", response_id="p1", model="gpt-6.2-sol",
                   usage={"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7}) \
            + line(505, "event_msg", type="token_count", info={"total_token_usage": {"total_tokens": 107}, "last_token_usage":
                   {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 7}}) \
            + line(506, "event_msg", type="task_complete") + line(900, "response_item", type="reasoning", id="r2")
        self.codex.mkdir()
        (self.codex / "rollout.jsonl").write_text(text)
        self.count()
        agent = self.report()["agents"][0]
        self.assertEqual((agent["tool"], agent["role"], round(agent["active"]), agent["input"], agent["cacheRead"], agent["output"]),
                         ("Codex", "codex", 10 + 20 + 1 + 5, 40, 60, 7))
        self.assertAlmostEqual(agent["cost"], (40 * 2 + 60 * 0.10 + 7 * 10) / 1e6)


    def test_a_fork_and_the_old_form_of_usage(self):
        def line(at, kind, **payload):
            return json.dumps({"timestamp": stamp(DAY + at), "type": kind, "payload": payload}) + "\n"

        def used(given, out):
            return {"input_tokens": given, "cached_input_tokens": given * 6 // 10, "output_tokens": out}

        def snapshot(at, given, out, last):                           # the total of the session so far, and of one request
            return line(at, "event_msg", type="token_count", info={"total_token_usage": used(given, out),
                                                                    "last_token_usage": used(100, last)})
        copied = line(0, "event_msg", type="task_started") + line(10, "response_item", type="reasoning", id="r1") \
            + snapshot(10, 100, 7, 7) + snapshot(11, 100, 7, 7)       # the same snapshot again
        head = lambda sid: line(0, "session_meta", session_id=sid, cwd=str(self.shop)) \
            + line(0, "turn_context", cwd=str(self.shop), model="gpt-6.2-sol")

        def tokens():
            self.count()
            row = self.report()
            return tuple(sum(a[k] for a in row["agents"]) for k in ("input", "cacheRead", "output"))
        self.codex.mkdir()
        (self.codex / "a.jsonl").write_text(head("c1") + copied)
        fork = head("c2") + copied + line(20, "response_item", type="reasoning", id="r2") + snapshot(20, 200, 16, 9)
        (self.codex / "b.jsonl").write_text(fork)
        self.assertEqual(tokens(), (80, 120, 16))
        self.assertEqual(self.active(), 20)
        (self.codex / "b.jsonl").write_text(fork + snapshot(30, 500, 40, 24))      # grown: only what the total rose by
        self.assertEqual(tokens(), (200, 300, 40))
        # a rollout with a token_usage_record never uses token_count, also what it had taken from it before
        record = line(40, "token_usage_record", response_id="p9", model="gpt-6.2-sol", usage=used(100, 8))
        (self.codex / "b.jsonl").write_text(fork + snapshot(30, 500, 40, 24) + record + snapshot(41, 600, 48, 8))
        self.assertEqual(tokens(), (80, 120, 15))                     # of a: 100 in, 7 out; of b: the record alone


class KeptTest(Case):
    def test_private_and_without_text_or_paths(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.count()
        self.assertEqual((self.store.stat().st_mode & 0o777, (self.store / "hours.db").stat().st_mode & 0o777), (0o700, 0o600))
        kept = b"".join(f.read_bytes() for f in self.store.iterdir())
        self.assertNotIn(SECRET.encode(), kept)
        self.assertNotIn(str(self.tmp).encode(), kept)

    def test_a_newer_definition_replaces_a_day_and_does_not_add_to_it(self):
        path = self.write("a", Log(self.shop).msg(0).run(0))
        self.count()
        self.write("b", Log(self.portal).msg(0).run(0))
        self.count()
        real, calls = hours.Counter.save, []

        def breaks(counter, *args):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            real(counter, *args)
        with mock.patch.object(hours, "DEFINITION", hours.DEFINITION + 1):
            with mock.patch.object(hours.Counter, "save", breaks), self.assertRaises(KeyboardInterrupt):
                self.count()
            self.assertEqual([self.active("acme"), self.active("globex")], [30, 30])     # until complete: the old one
            self.count()
            self.assertEqual(self.active(), 30)
            self.assertEqual(hours.report(self.store, "2026-03")["older"], None)
            path.unlink()
        self.assertEqual(self.active(), 30)
        # under the next definition one log of the day is gone: the day stays as it was, and says by which rule
        with mock.patch.object(hours, "DEFINITION", hours.DEFINITION + 2):
            self.count()
            got = hours.report(self.store, "2026-03")
            self.assertEqual([self.active("acme"), self.active("globex")], [30, 30])
            self.assertEqual(got["older"], {"days": 1, "definitions": [hours.DEFINITION - 1]})
            self.assertEqual({r["definition"] for r in csv.DictReader(io.StringIO(hours.csv_text(self.store, "2026-03")))},
                             {str(hours.DEFINITION - 1)})
            self.assertIn(f"1 day is counted by an earlier rule (definition {hours.DEFINITION - 1})", server.hours_text(got, {}))

    def test_csv(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.write("s/subagents/agent-1", Log(self.shop, True).msg(0, who="coordinator").says(5, model="claude-opus-5-6"),
                   {"agentType": "x\r=1+1"})
        self.write("s/subagents/agent-2", Log(self.shop, True).msg(0, who="coordinator").says(5), {"agentType": " \t=2"})
        self.count()
        text = hours.csv_text(self.store, "2026-03")
        rows = list(csv.DictReader(io.StringIO(text, newline="")))
        self.assertEqual(len(rows), 4)                                 # a row of each agent, one of the day
        by = {r["role"]: r for r in rows}
        self.assertEqual(sorted(by), ["' \t=2", "all agents, whole day", "main session", "x\r=1+1"])
        self.assertIn('"x\r=1+1"', text)                              # a return inside a name stays inside its field
        main, priced, day = by["main session"], by["x\r=1+1"], by["all agents, whole day"]
        self.assertEqual((main["cost_usd_list_price"], main["price_known"], main["unpriced_tokens"], main["active_seconds"],
                          main["active_hours"]), ("", "no", "11", "30.0", "0.0083"))
        self.assertEqual((priced["price_known"], priced["unpriced_tokens"]), ("yes", "0"))
        self.assertGreater(float(priced["cost_usd_list_price"]), 0)
        self.assertEqual((day["clock_seconds"], day["recorded_from"], day["recorded_to"], day["definition"]),
                         ("30.0", "2026-03-10", "2026-03-11", str(hours.DEFINITION)))
        got = hours.report(self.store, "2026-03")
        self.assertEqual((got["recorded"], got["partial"]), (["2026-03-10", "2026-03-11"], True))
        self.assertEqual(hours.csv_text(self.store, "2026-03", "globex").splitlines()[1:], [])


class CostTest(Case):
    def test_the_counted_tokens_at_list_price_with_subagents(self):
        each = dict(input_tokens=1_000_000, cache_read_input_tokens=1_000_000,
                    cache_creation={"ephemeral_5m_input_tokens": 1_000_000, "ephemeral_1h_input_tokens": 1_000_000})
        log = Log(self.shop).msg(0).says(5, model="claude-opus-5-6", out=1_000_000, **each)     # 4 + 20 + 0.20 + 5 + 8
        log.says(6, model="claude-haiku-5-5", out=0, input_tokens=100_000)                       # 0.01
        log.says(7, model="claude-haiku-5-5", out=0, input_tokens=200_000)                       # over 100k: 0.10
        log.says(8, model="claude-x").says(9, model="claude-opus-5-6", speed="fast")             # no price for either
        self.write("a", log)
        self.write("s/subagents/agent-1", Log(self.shop, True).msg(0, who="coordinator")
                   .says(5, model="claude-sonnet-5-6-20261101", out=100_000, input_tokens=0),    # 1.00
                   {"agentType": "builder", "description": "SHOP-142"})
        self.count()
        row, unpriced = self.report(), ["claude-opus-5-6 (fast)", "claude-x"]
        self.assertAlmostEqual(row["cost"], 37.2 + 0.01 + 0.10 + 1.0)
        self.assertEqual(row["unpriced"], unpriced)
        builder = next(a for a in row["agents"] if a["role"] == "builder")
        ticket = next(t for t in row["tickets"] if t["ticket"] == "SHOP-142")
        self.assertEqual([(round(x["cost"], 2), x["unpriced"]) for x in (builder, ticket)], [(1.0, [])] * 2)
        text = hours.csv_text(self.store, "2026-03")
        priced = [float(r["cost_usd_list_price"]) for r in csv.DictReader(io.StringIO(text)) if r["cost_usd_list_price"]]
        self.assertAlmostEqual(sum(priced), row["cost"], places=3)
        self.assertRegex(hours.report(self.store, "2026-03")["pricesOf"], r"^\d{4}-\d\d-\d\d$")

    def test_a_customer_json_that_cannot_be_read_stops_the_count(self):
        base = self.tmp / "customers"
        good = {c["id"]: json.dumps({"name": c["name"], "folders": c["folders"]}) for c in self.configs}
        for cid, text in (("acme", good["acme"]), ("globex", "{")):
            (base / cid).mkdir(parents=True)
            (base / cid / "customer.json").write_text(text)
        self.write("a", Log(self.portal).msg(0).run(0))
        with mock.patch.object(pm_config, "BASE", base), mock.patch.object(server, "CLAUDE_PROJECTS", self.claude), \
                mock.patch.object(server, "CODEX_SESSIONS", self.codex), mock.patch.object(server, "QLOG", self.questions):
            def command(*more):
                out, err, code = io.StringIO(), io.StringIO(), 0
                with mock.patch.object(server, "HOURS_DIR", self.store), mock.patch.object(server, "load_config"), \
                        mock.patch.object(sys, "argv", ["server.py", "hours", "--month", "2026-03", "--root", str(self.root), *more]), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    try:
                        server.main()
                    except SystemExit as e:
                        code = e.code
                return out.getvalue(), err.getvalue(), code

            def run():
                server.count_hours(self.root, self.store)
                got = hours.report(self.store, "2026-03")
                return (got["problem"] or {}).get("who", []), [c["customer"] for c in got["customers"]]
            self.assertEqual(run(), (["globex"], []))
            os.chmod(base, 0)                                          # not even the list of customers
            self.addCleanup(os.chmod, base, 0o700)
            self.assertEqual(run(), (["(the customers folder)"], []))
            os.chmod(base, 0o700)
            (base / "globex" / "customer.json").write_text(good["globex"])
            self.assertEqual(run(), ([], ["globex"]))                  # taken up in the next run
            (base / "globex" / "customer.json").write_text("{")
            out, err, code = command("--csv")
            self.assertTrue(out.startswith("day,customer"))
            self.assertRegex(err, r"Counting stopped at \d.*customer\.json of globex")
            self.assertEqual(code, 1)
            self.assertRegex(command()[0], r"Counting stopped at \d.*globex")
            (base / "globex" / "customer.json").write_text(good["globex"])
            with mock.patch.object(hours.Counter, "take_in", side_effect=PermissionError):
                out, err, code = command("--csv")
                self.assertRegex(err, r"The count of \d.* failed")
                self.assertEqual(code, 1)
                self.assertRegex(command()[0], r"The count of \d.* failed")
            err, code = command("--csv")[1:]
            self.assertRegex(err, r"^Merges can be missing\. Could not be read at the last count: [^\n]+\.\n$")
            self.assertEqual(code, 1)                                  # the made-up repos are no repos for git
            self.assertEqual(command("--count"), ("", err, 0))         # the hours are well: named, and not a failure
            for repo in self.root.rglob(".git"):
                subprocess.run(["git", "init", "-q", str(repo.parent)], check=True)
            self.assertEqual(command("--csv")[1:], ("", 0))


ME, OTHER, GITHUB = ("Ann Example", "ann@example.com"), ("Carl Colleague", "carl@example.com"), ("GitHub", "noreply@github.com")


class StatsCase(Case):
    """What stands beside the hours, with made-up repos that are never fetched."""

    def setUp(self):
        super().setUp()
        nobody = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull})
        nobody.start()
        self.addCleanup(nobody.stop)
        self.tips = {}

    def git(self, repo, *args, at=0, author=ME, committer=ME):
        when = f"{int(DAY + at)} +0000"
        env = {**os.environ, "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1], "GIT_AUTHOR_DATE": when,
               "GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1], "GIT_COMMITTER_DATE": when}
        return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True, input="").stdout.strip()

    def commit(self, repo, at, subject, body="", author=ME, committer=ME, side=(), branch="main", base=None):
        """One commit on a branch of origin. side: the authors of the commits of a side that it merges, which was started
        from the branch base."""
        if repo not in self.tips:
            self.git(repo, "init", "-q")
            self.git(repo, "config", "user.name", "Example, Ann")            # as a company writes it, and another address
            self.git(repo, "config", "user.email", "a.example@example.org")
            self.git(repo, "config", "remote.origin.url", "git@git.example.com:acme/shop.git")
            self.tree = self.git(repo, "mktree")
            self.tips[repo] = {"main": self.git(repo, "commit-tree", self.tree, "-m", "first", at=-200 * 86400)}
        tips = self.tips[repo]
        parents, tip = [tips.setdefault(branch, tips["main"])], tips[base or branch]
        for n, who in enumerate(side):
            tip = self.git(repo, "commit-tree", self.tree, "-p", tip, "-m", f"step {n}", at=at - 600 + n, author=who)
        parents += [tip] if side else []
        tips[branch] = self.git(repo, "commit-tree", self.tree, *(x for p in parents for x in ("-p", p)), "-m", subject + "\n\n" + body,
                                at=at, author=author, committer=committer)
        self.git(repo, "update-ref", "refs/remotes/origin/" + branch, tips[branch])

    def count(self, now=DAY + 86400, then=stats.count):
        return super().count(now, then=then)

    def kept(self, query):
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            return sorted(db.execute(query).fetchall())

    def stats(self, customer="acme", month="2026-03"):
        return next((c["stats"] for c in stats.report(self.store, month)["customers"] if c["customer"] == customer), None)

    def ticket(self, name, **files):
        folder = self.shop / ".agent-work" / "tickets" / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, text in files.items():
            (folder / (file + ".md")).write_text(text)
            os.utime(folder / (file + ".md"), (DAY, DAY))
        return folder


class DeliveredTest(StatsCase):
    def merges(self, what="number, ticket"):
        return self.kept(f"select {what} from merges")

    def test_every_form_of_a_merge_once_and_only_his(self):
        self.write("a", Log(self.shop).msg(-5 * 86400).run(-5 * 86400))
        for at, subject, more in (
                (10, "Merge pull request #11 from acme/feat/a", dict(body="A title", side=[ME])),
                (20, "Another title (#12)", dict(committer=GITHUB)),
                (30, "Merge branch 'feat/c' into 'main'", dict(body="C\n\nSee merge request acme/shop!13", side=[ME, ME, OTHER], author=OTHER)),
                (40, "Merge pull request 14 from feat/d into main", dict(side=[ME])),
                (50, "Merged PR 15: a title", {}),
                (55, "Merged PR 11: another number 11, from where the repo was before", {}),
                # none of his, or no merge request
                (60, "Merge pull request #21 from acme/feat/x", dict(side=[OTHER])),
                (61, "Merge pull request #22 from acme/feat/y", dict(side=[ME, OTHER, OTHER])),       # he only helped
                (62, "A title (#23)", dict(author=OTHER, committer=GITHUB)),
                (63, "fix: about an issue (#24)", {}),
                (64, "Merge pull request #25 from acme/develop", dict(side=[ME])),
                (65, "Merge branch 'release/2.0' into 'main'", dict(body="See merge request acme/shop!26", side=[ME])),
                (66, "Merge branch 'main' into feat/a", dict(side=[ME]))):
            self.commit(self.shop, at, subject, **more)
        self.commit(self.shop, 2 * 86400, "Merge pull request #11 from acme/feat/a", body="A title", side=[ME], branch="production")
        # merged into a branch that is not long-lived: delivered by the merge of that one, when it comes
        self.commit(self.shop, 70, "Merge pull request #27 from acme/feat/z", side=[ME], branch="feat/long")
        self.commit(self.shop, 86400, "Merge pull request #28 from acme/feat/long", side=[ME], base="feat/long")
        # main is far behind: what develop had already is not what this one brought
        for n in range(3):
            self.commit(self.shop, 80 + n, "step of another", author=OTHER, branch="develop")
            self.commit(self.shop, 90 + n, "step of another", author=OTHER, branch="feat/cloud-dev")       # long-lived, by what it is called
        self.commit(self.shop, 86400 + 9, "Merge pull request #29 from acme/feat/late", side=[ME], base="develop")
        self.commit(self.shop, 86400 + 10, "Merge pull request #30 from acme/feat/later", side=[ME], base="feat/cloud-dev")
        self.count(DAY + 3 * 86400)
        first = [("azure", "11", "2026-03-10"), ("azure", "14", "2026-03-10"), ("azure", "15", "2026-03-10"), ("github", "11", "2026-03-10"),
                 ("github", "12", "2026-03-10"), ("github", "28", "2026-03-11"), ("github", "29", "2026-03-11"),
                 ("github", "30", "2026-03-11"), ("gitlab", "13", "2026-03-10")]
        self.assertEqual(self.merges("kind, number, day"), first)
        # the folder gets another name, then the repo another address: the same merges, under the name of now
        moved = self.shop.with_name("store")
        self.shop.rename(moved)
        self.count(DAY + 3 * 86400)
        self.assertEqual((self.merges("kind, number, day"), self.kept("select distinct repo from merges")), (first, [("store",)]))
        self.git(moved, "config", "remote.origin.url", "https://ann@git.example.org/new/shop.git")
        self.count(DAY + 3 * 86400)
        self.assertEqual(self.merges("kind, number, day"), first)
        shutil.rmtree(moved / ".git")                                  # a repo that is gone takes nothing with it
        self.count(DAY + 3 * 86400)
        self.assertEqual(self.merges("kind, number, day"), first)

    def test_a_ticket_only_when_all_that_is_named_agrees(self):
        ids = dict.fromkeys(("SHOP-1", "SHOP-12", "SHOP-12-followup", "41", "42", "upload-limits", "review"), "")
        for branch, title, body, tickets in (
                ("feat/SHOP-12-cart", "x", "", "SHOP-12"), ("x", "shop-12: cart", "", "SHOP-12"),
                ("x", "SHOP-12-followup", "", "SHOP-12-followup"), ("x", "XSHOP-12", "", ""),
                ("x", "SHOP-123", "", "SHOP-123"), ("feat/SHOP-12", "SHOP-99: cart", "", "SHOP-12 SHOP-99"),       # a key without a folder
                ("feat/SHOP-1", "SHOP-12", "", "SHOP-1 SHOP-12"), ("feat/41-cart", "x", "", "41"), ("x", "cart (#41)", "", "41"),
                ("x", "41 carts", "", ""), ("x", "x", "Closes #41", "41"), ("x", "x", "as in #41", ""), ("x", "x", "For SHOP-12.", "SHOP-12"),
                ("x", "x", "SHOP-1, SHOP-12", "SHOP-1 SHOP-12"), ("x", "x", "Closes #41; work for SHOP-12", "41 SHOP-12"),
                ("x", "x", "Closes #41 and #42.", "41 42"), ("x", "x", "Fixes: #41, #42 & #43", "41 42 43"), ("x", "x", "Closes #43, as in #41", ""),
                ("feat/SHOP-12", "x", "after SHOP-1", "SHOP-1 SHOP-12"), ("fix/upload-limits", "x", "", "upload-limits"),
                ("fix/7-upload-limits", "x", "", "upload-limits"), ("fix/upload-limits", "SHOP-1", "", "SHOP-1 upload-limits"),
                ("x", "the upload-limits", "", ""), ("feat/review", "x", "", "")):
            with self.subTest(branch=branch, title=title, body=body):
                self.assertEqual(stats.evidence(branch, title, body, ids), set(tickets.split()))

    def test_every_copy_tells_the_ticket_and_a_later_count_corrects_it(self):
        self.write("a", Log(self.shop).msg(-5 * 86400).run(-5 * 86400))
        for ticket in ("SHOP-17", "SHOP-18", "SHOP-19"):
            self.ticket(ticket)
        for n, other in ((17, "SHOP-17"), (18, "SHOP-19")):
            self.commit(self.shop, n, f"{'A title' if n == 17 else 'SHOP-18: title'} (#{n})", committer=GITHUB)
            self.commit(self.shop, 86400 + n, f"Merge pull request #{n} from acme/feat/{other}", side=[ME], branch="production")
        self.count(DAY + 3 * 86400)
        self.assertEqual(self.merges("number, day, ticket"), [("17", "2026-03-10", "SHOP-17"), ("18", "2026-03-10", "")])       # 18: two tickets
        self.commit(self.shop, 2 * 86400, "Merge pull request #17 from acme/feat/SHOP-19", side=[ME], branch="staging")
        self.count(DAY + 3 * 86400)
        self.assertEqual(self.merges()[0], ("17", ""))

    def test_a_ticket_by_the_branch_in_its_report(self):
        self.ticket("SHOP-150", brief="Build it on branch `feat/blue`.")
        self.ticket("SHOP-151", brief="On branch feat/shared, which SHOP-152 builds")
        self.ticket("SHOP-152", builder="On branch feat/shared")       # a report goes before a brief
        for ticket in ("SHOP-153", "SHOP-154"):
            self.ticket(ticket, builder="On branch feat/both")
        for part in ("a", "b"):
            (self.ticket("SHOP-155") / part).mkdir()
            (self.ticket("SHOP-155") / part / "builder.md").write_text(f"On branch feat/part-{part}")
        self.write("a", Log(self.shop).msg(0).run(0).add(50, "pr-link", prNumber=33, prRepository="acme/shop"))       # a link tells nothing
        for n, branch in ((32, "feat/blue"), (33, "feat/green"), (34, "feat/shared"), (36, "feat/both"), (37, "feat/part-a"), (38, "feat/part-b")):
            self.commit(self.shop, 100 + n, f"Merge pull request #{n} from acme/{branch}", side=[ME])
        self.count()
        tied = [("32", "SHOP-150"), ("33", ""), ("34", "SHOP-152"), ("36", ""), ("37", "SHOP-155"), ("38", "SHOP-155")]
        self.assertEqual(self.merges(), tied)
        shutil.rmtree(self.shop / ".agent-work" / "tickets" / "SHOP-150")         # cleaned away: what it said is known
        self.commit(self.shop, 200, "Merge pull request #35 from acme/feat/red", side=[ME])
        self.count()
        self.assertEqual(self.merges(), sorted([*tied, ("35", "")]))
        got = self.stats()
        self.assertEqual((got["merges"], got["tied"], got["tickets"]), (7, 4, 3))

    def work(self, ticket, at, seconds, role="builder", repo=None, cwd=None):
        """An agent with this ticket's brief, which stands in cwd."""
        repo = repo or self.shop
        (repo / ".agent-work" / "tickets" / ticket).mkdir(parents=True, exist_ok=True)
        self.write(f"{repo.name}-{ticket}-{role}-{at}", Log(cwd or repo).add(at, "agent-setting", agentSetting=role)
                   .msg(at, f"Brief: {repo}/.agent-work/tickets/{ticket}/brief.md", who="coordinator").run(at, seconds=seconds - 10))

    def test_one_name_in_two_workspaces_is_two_tickets_but_a_key_is_one(self):
        hub = self.root / "C-Acme" / "hub"
        for ticket, here, there in (("41", 600, 900), ("SHOP-9", 100, 200)):
            self.work(ticket, 86400, here)
            self.work(ticket, 86400 + 2000, there, repo=hub)
        for n, name in ((1, "41"), (2, "SHOP-9")):
            self.commit(self.shop, 2 * 86400 + n, f"Merge pull request #{n} from acme/feat/{name}", side=[ME])
        self.write("first", Log(self.portal).msg(0).run(0))
        self.count(DAY + 3 * 86400)
        rows = {r["ticket"]: (r["workspace"], r["active_seconds"]) for r in csv.DictReader(io.StringIO(stats.tickets_csv(self.store, "2026-03", "acme")))}
        self.assertEqual(rows, {"41": ("shop", "600.0"), "SHOP-9": ("", "300.0"), stats.REST: ("", "900.0")})
        # two agents in one repo, each on another 41: whose these hours are, the record does not tell
        self.work("41", 86400 + 4000, 3600, repo=hub, cwd=self.shop)
        self.count(DAY + 3 * 86400)
        row = lambda: {r["ticket"]: [r.get(k) for k in ("active_seconds", "in_median", "why_not_in_median", "hours_certain")]
                       for r in csv.DictReader(io.StringIO(stats.tickets_csv(self.store, "2026-03", "acme")))}
        self.assertEqual((row()["41"], row()[stats.REST][0]), (["0", "no", "hours that can also be of another ticket with its name", "no"], "2410.0"))
        self.assertIn("25 min on a name that two tickets have", dict((x[0], x[2]) for x in stats.lines(self.stats()))["Not in those figures"])
        self.work("41", 86400 + 9000, 500, cwd=hub)                    # and some that are its own for certain
        self.write("hub-41-builder-88400", "")
        shutil.rmtree(self.store)
        self.count(DAY + 3 * 86400)
        self.assertEqual(row()["41"], ["500.0", "yes", "", "no"])

    def test_a_ticket_counts_whole_in_the_month_of_its_last_merge_or_is_left_out(self):
        for ticket, days, merged in (("SHOP-200", (1, 2), (1, 3)), ("SHOP-201", (2,), (3,)), ("SHOP-202", (0,), (3,)), ("SHOP-203", (2, 25), (3,)),
                                     ("SHOP-204", (2,), (3, 25)), ("SHOP-205", (), (3,)), ("SHOP-206", (2,), (3,)), ("SHOP-207", (2,), (3,))):
            for day in days:
                self.work(ticket, day * 86400, 60 if ticket == "SHOP-201" else 100, "reviewer" if ticket == "SHOP-207" else "builder")
            self.ticket(ticket)
            for day in merged:
                self.commit(self.shop, day * 86400 + int(ticket[-1]) * 1000, f"Merge pull request #{ticket[-3:]}{day} from acme/{ticket}", side=[ME])
        os.utime(self.ticket("SHOP-206", brief="x") / "brief.md", (DAY - 9 * 86400,) * 2)      # written before the record
        # an agent on two tickets, and also without one: that can be of each
        for n, name in ((8, "SHOP-208"), (9, "SHOP-209")):
            self.work(name, 2 * 86400 + 5000, 100)
            self.commit(self.shop, 3 * 86400 + n * 1000, f"Merge pull request #{n} from acme/{name}", side=[ME])
        both = Log(self.root / "worktrees" / "shop-SHOP-208", True).msg(2 * 86400 + 9000, "no path", who="coordinator").run(2 * 86400 + 9000)
        for n, cwd in enumerate((self.shop, self.root / "worktrees" / "shop-SHOP-209")):
            both.cwd = str(cwd)
            both.run(2 * 86400 + 9030 + n * 90, seconds=80 - 60 * n)
        self.write("s/subagents/agent-1", both, {"agentType": "reviewer"})
        self.count(DAY + 30 * 86400)
        got = self.stats()
        self.assertEqual((got["merges"], got["tickets"], got["whole"], got["later"], got["lacks"]),
                         (11, 9, 4, 1, {"began before": 2, "goes on": 1, "no hours": 1, "not built": 1}))
        said = {label: " ".join((figures, text)) for label, figures, text in stats.lines(got)}
        self.assertIn("1 ticket counts in the month of its last merge.", said["Delivered"])
        self.assertIn("2 of 4 tickets have hours that are not certain and not counted.", said["Per ticket"])
        # of all: 1,110 s in March and 100 s in April, of a ticket that went on
        self.assertEqual(said["All hours over the delivered tickets"], "2 min 14 s a ticket. This month's work that is not finished is in it, and the hours of "
                                                                      "these tickets in other months; hours from before 10 March are not.")
        self.assertEqual({k: round(v) for k, v in got["active"].items()}, {"median": 130, "average": 130, "least": 60, "most": 200})
        self.assertIsNone(got["cost"])                                 # a model without a price: no price, not 0
        self.assertEqual(self.stats(month="2026-04")["tickets"], 1)
        rows = {r["ticket"]: r for r in csv.DictReader(io.StringIO(stats.tickets_csv(self.store, "2026-03")))}
        self.assertEqual([rows["SHOP-200"][k] for k in ("customer", "first_day", "last_day", "merged_day", "merge_requests", "active_seconds",
                                                        "cost_usd_list_price", "price_known", "fix_rounds", "in_median", "hours_certain", "recorded_from")],
                         ["acme", "2026-03-11", "2026-03-12", "2026-03-13", "2", "200.0", "", "no", "", "yes", "yes", "2026-03-10"])
        self.assertEqual([rows["SHOP-208"][k] for k in ("active_seconds", "in_median", "why_not_in_median", "hours_certain")], ["130.0", "yes", "", "no"])
        self.assertEqual((rows["SHOP-202"]["in_median"], rows["SHOP-202"]["why_not_in_median"]), ("no", "may have begun before the record"))
        self.assertEqual(rows["SHOP-207"]["why_not_in_median"], "no builder's hours found for it")
        self.assertNotIn("SHOP-204", rows)
        # the columns of this month add up to the customer's month; those of all hours have another month's as well
        month = {m: next(c for c in hours.report(self.store, m)["customers"] if c["customer"] == "acme")["active"] for m in ("2026-03", "2026-04")}
        for m in month:
            rows = list(csv.DictReader(io.StringIO(stats.tickets_csv(self.store, m, "acme"))))
            self.assertAlmostEqual(sum(float(r["active_seconds_this_month"]) for r in rows), month[m], places=1)
            self.assertEqual(rows[-1]["ticket"], stats.REST)
        self.assertEqual(round(sum(float(r["active_seconds"]) for r in rows) - month["2026-04"]), 100)          # of SHOP-204, in March

    def test_fix_rounds_as_reports_name_them(self):
        status = "# Bo (builder) · T-1\nStatus: pass · abc\n"
        for reports, files, rounds in (
                (["# Bo\n## Round 1\n## Round 2\n## Round 3\ntext\n## Round 2\n"], (), 2), (["## Fix round 1\n## Fix round 2 (2026-03-01)"], (), 2),
                (["## Round 2 (2026-03-01): fix round 1"], (), 1), (["## G1, round 2\n## G2, round 2\n## G1, round 1"], (), 2),
                (["## Part A round 1"], (), 0), (["## Fix round 2.4.2-1 (2026-03-01)\n## Fix round 2.4.2-2"], (), 2),
                (["# Bo (builder) · T-1, round 2\n", "# Bo (builder) · T-1, fix round 1\n"], (), 1), (["## Built"], ("fix-round-1", "fix-round-2", "brief"), 2),
                (["## Round 2026-03-01d\n### Correction to round 2"], (), None), ([status], (), 0), ([status + "## Round 2"], ("fix-1",), 1),
                (["## Built"], ("fix-pr-3",), None), ([], ("fix-round-1",), None)):
            with self.subTest(reports=reports, files=files):
                self.assertEqual(stats.rounds_of(reports, files), rounds)

    def test_fix_rounds_stay_and_an_old_fetch_or_a_repo_that_fails_is_said(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        folder = self.ticket("SHOP-142", builder="## Round 2\n## Round 3\n")
        self.ticket("SHOP-143", brief="no report")
        for n in (2, 3):
            self.commit(self.shop, 100 + n, f"Merge pull request #{n} from acme/SHOP-14{n}", side=[ME])
        for file in (self.shop / ".git" / "logs" / "refs" / "remotes" / "origin" / "main", self.shop / ".git" / "packed-refs"):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("")
            os.utime(file, (DAY + 200,) * 2)
        shutil.rmtree(self.portal / ".git")
        self.count(DAY + 86400)
        self.assertEqual(self.stats()["behind"], [])
        shutil.rmtree(folder)
        (self.portal / ".git").mkdir()                                 # git cannot read it, and nothing else is known of this customer
        self.count(DAY + 4 * 86400)
        got = self.stats()
        self.assertEqual((got["rounds"]["median"], got["roundsOf"]), (2, 1))           # of SHOP-143 none are known: not 0
        about = {label: (figures, more) for label, figures, more in stats.lines(got)}
        self.assertEqual(about["Delivered, maybe more"], ("", "Merges after the last fetch are not counted. shop: fetched on 10 March."))
        self.assertEqual(list(about)[:3], ["Delivered", "Delivered, maybe more", "Your own time (estimate)"])
        self.assertEqual(stats.lines(self.stats("globex"))[0][2], "Merges after the last fetch are not counted. portal: could not be read.")
        report = stats.report(self.store, "2026-03")["stats"]
        self.assertIn({"customer": "globex", "repo": "portal"}, report["failed"])
        self.assertEqual(stats.failed_text(report, "globex"), "Merges can be missing. Could not be read at the last count: portal.")
        self.assertEqual(stats.failed_text(report, "acme"), "")
        rows = [r for r in csv.DictReader(io.StringIO(stats.csv_text(self.store, "2026-03", "acme"))) if r["role"] == "all agents, whole day"]
        self.assertEqual({r["merges_may_be_missing"] for r in rows}, {"shop: fetched on 10 March."})


class YourTimeTest(StatsCase):
    def test_all_on_one_line_in_time(self):
        self.write("a", Log(self.shop).msg(0).says(5).msg(300).says(305).msg(2000).says(2005))
        self.write("b", Log(self.portal).msg(100).says(105).msg(900).says(905).msg(1501).says(1505))
        self.count()
        # acme: 120 alone, 200 since globex, 499 since globex; globex: 100, 600, and 120 as it was 601 later
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            self.assertEqual(stats.own_time(db, DAY - 86400, DAY + 86400), {("2026-03-10", "acme"): 819, ("2026-03-10", "globex"): 820})
            self.assertEqual(stats.own_time(db, DAY + 1, DAY + 400), {("2026-03-10", "acme"): 200, ("2026-03-10", "globex"): 100})
        self.assertEqual(self.stats()["ownMin"], hours.whole_minutes(819))
        self.assertEqual([stats.roughly(m) for m in (2, 14, 118, 128, 721)], ["Under 5 min", "15 min", "2 h", "2 h", "12 h"])
        said = {label: figures for label, figures, _ in stats.lines(self.stats())}
        self.assertEqual(said["Your own time (estimate)"], "About 15 min,")

    def test_answers_and_waits_from_the_logs_and_the_page(self):
        by_hand = dict(permissionDecision={"decision": "accept", "source": "user_temporary"})
        log = Log(self.shop).msg(0).run(0, "AskUserQuestion", 60, "", **by_hand).run(100, "Bash", 30, toolDenialKind="user-rejected")
        log.run(1000, "Bash", 500, "make the shop", **by_hand)         # the office saw when he answered
        log.run(3000, "Bash", 500, "make that", **by_hand)             # nobody knows when
        log.run(4000, "AskUserQuestion", 9 * 3600, "", **by_hand).run(40000, "AskUserQuestion", 60, "").says(40100)               # the last: it went on by itself
        self.write("a", log)
        q = dict(cwd=str(self.shop), address="t", viewOnly=False, screen="")
        asked = lambda kind, status, a, b, **more: json.dumps({**q, "kind": kind, "status": status, "askedAt": DAY + a, "answeredAt": DAY + b, **more})
        self.questions.write_text("\n".join((
            asked("blocked", "answered", 1012, 1100, screen="make the shop"), asked("blocked", "answered", 50000, 50040),
            asked("blocked", "answered", 30, 75, address="another", viewOnly=True),      # of another agent, while the first one waits as well
            asked("blocked", "answered", 50010, 50030, address="third", viewOnly=True),
            asked("blocked", "answered", 12, 68),                     # the first question of the log, as the office saw it
            asked("blocked", "answered", 60000, 60041), asked("blocked", "answered", 60020, 60063, address="t2"),        # two terminals in one folder
            asked("blocked", "answered", 60001, 60040),               # and one of them twice
            asked("reply", "answered", 51000, 51500), asked("reply", "closed", 52000, 52100), asked("blocked", "closed", 53000, 53100),
            asked("blocked", "open", 54000, 54100), "{")))
        self.count()
        with contextlib.closing(sqlite3.connect(self.store / "hours.db")) as db:
            self.assertEqual(sorted(round(s) for _, _, s in stats._waits(db, DAY, DAY + 86400)), [20, 30, 40, 41, 43, 45, 60, 90, 32400])
        got = self.stats()
        self.assertEqual((got["waitsN"], got["nights"], got["waits"]["median"]), (8, 1, 42))
        self.assertEqual(self.kept("select count(*) from actions where kind = 'message'"), [(1,)])
        self.assertIn(51500, [round(at - DAY) for at, in self.kept("select at from actions")])
        self.assertNotIn(52100, [round(at - DAY) for at, in self.kept("select at from actions")])


class BesideTest(StatsCase):
    """The record of the hours is the same with and without this, whatever happens to this."""
    HOURS, BESIDE = ("rows", "spans", "typed", "gave"), ("actions", "waits", "merges", "tickets", "branches", "repos")

    def all(self, tables):
        return [self.kept("select * from " + t) for t in tables]

    def test_an_old_record_goes_over_and_a_crash_leaves_it(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.write("b", Log(self.portal).msg(100).run(100))
        self.git(self.portal, "init", "-q")
        self.commit(self.shop, 200, "Merge pull request #1 from acme/SHOP-142", side=[ME])
        self.count(then=None)
        old, seen = self.all(self.HOURS), hours.report(self.store, "2026-03")
        self.assertIsNone(stats.report(self.store, "2026-03")["stats"]["counted"])
        self.assertNotIn("stats", stats.report(self.store, "2026-03")["customers"][0])

        def breaks_everywhere(now, says):
            before = stats.report(self.store, "2026-03")
            for broken in ("_from_the_page", "_read_tickets", "_read_repos", "_record_start"):
                with self.subTest(broken=broken):
                    with mock.patch.object(stats, broken, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        self.count(now)
                    got = stats.report(self.store, "2026-03")
                    self.assertIsNone(got["problem"])
                    self.assertIn(says, stats.problem_text(got["stats"]))
                    self.assertEqual(([c.get("about") for c in got["customers"]], got["stats"]["counted"]),
                                     ([c.get("about") for c in before["customers"]], before["stats"]["counted"]))
        breaks_everywhere(DAY + 86400, "There are none yet.")
        self.assertEqual((self.all(self.HOURS), [(c["customer"], c["active"]) for c in hours.report(self.store, "2026-03")["customers"]]),
                         (old, [(c["customer"], c["active"]) for c in seen["customers"]]))
        self.count()
        first = self.all(self.BESIDE)
        self.assertEqual((self.stats()["merges"], stats.problem_text(stats.report(self.store, "2026-03")["stats"])), (1, ""))
        self.count(DAY + 90000)
        self.assertEqual((self.all(self.BESIDE), self.all(self.HOURS)), (first, old))
        # killed between the hours and this: that is said
        with self.assertRaises(KeyboardInterrupt):
            self.count(DAY + 95000, then=mock.Mock(side_effect=KeyboardInterrupt))
        self.assertIn("were last counted at 11 Mar 11:00; the count of 11 Mar 12:23 failed", stats.problem_text(stats.report(self.store, "2026-03")["stats"]))
        # something new, and a count that breaks off: the last whole one stays, with its own time
        self.commit(self.shop, 300, "Merge pull request #2 from acme/SHOP-142", side=[ME])
        breaks_everywhere(DAY + 95000, "were last counted at 11 Mar 11:00; the count of 11 Mar 12:23 failed")
        self.count(DAY + 99000)
        self.assertEqual(self.stats()["merges"], 2)
        kept = b"".join(f.read_bytes() for f in self.store.iterdir())
        for never in (SECRET, str(self.tmp), ME[0], ME[1], "git.example.com"):
            self.assertNotIn(never.encode(), kept)

    def test_what_is_said_and_the_csv(self):
        self.write("a", Log(self.shop).msg(0).run(0, seconds=50))
        for n, role in enumerate(("builder", "ecc:security-reviewer", "gardener")):
            self.write(f"s/subagents/agent-{n}", Log(self.shop, True).msg(0, who="coordinator").run(0, seconds=(110, 50, 10)[n]), {"agentType": role})
        self.git(self.shop, "init", "-q")                              # a repo without an origin has nothing to read
        self.commit(self.portal, 200, "Merge pull request #1 from globex/x", side=[ME])
        self.count()
        self.assertEqual([x[:2] for x in stats.lines(self.stats())], [("Your own time (estimate)", "Under 5 min,"),          # nothing where there is nothing
                         ("Agents' work", "Building 46% of active time, reviewing 23%, coordinating 23%, other 8%.")])
        self.assertEqual(stats.lines(self.stats("globex"))[0], ("Delivered", "1 merge request merged.", "It could not be tied to a ticket for certain."))
        old = list(csv.reader(io.StringIO(hours.csv_text(self.store, "2026-03"))))
        new = list(csv.reader(io.StringIO(stats.csv_text(self.store, "2026-03"))))
        self.assertEqual(new[0][len(old[0]):], ["work", *stats.COLUMNS])
        self.assertEqual([r[:len(old[0])] for r in new if r[1] != "globex"], old)
        by = list(csv.DictReader(io.StringIO(stats.csv_text(self.store, "2026-03"))))
        self.assertEqual({r["role"]: r["work"] for r in by if r["work"]}["gardener"], "other")
        self.assertEqual([round(sum(float(r[k] or 0) for r in by), 3) for k in ("own_time_estimate_seconds", "own_time_estimate_hours", "merge_requests")],
                         [120, 0.033, 1])
        self.assertEqual(stats.csv_text(self.store, "2026-03", "acme").count("globex"), 0)

    def test_the_figures_per_ticket_say_what_is_not_in_them(self):
        part = lambda active: {"active": active, "cost": active / 360, "unpriced": set()}

        def said(actives, outside=(7200, 3600), earlier=0, left=(), unsure=0, merges=(), **more):
            """actives: of the tickets in the figures, of which so many are unsure; left: (active, why) of the others; merges: (all, tied)"""
            tickets = [{"ticket": str(n), "space": "", "lacks": why, "rounds": None, "first": "2026-02-27" if earlier else "2026-03-02", "last": "2026-03-04", "merged": "2026-03-04", "old": False,
                        "unsure": n < unsure, "doubt": "", **part(a), "month": part(a - earlier), **more}
                       for n, (a, why) in enumerate([*((a, "") for a in actives), *left])]
            others = {"other": part(outside[0]), "double": part(0), "loose": part(outside[1])}
            active = sum(t["month"]["active"] for t in tickets) + sum(outside)
            c = {"active": active, "cost": active / 360, "unpriced": [], "agents": [], "tickets": []}
            merged = [("shop", str(n) if n < merges[1] else "", "") for n in range(merges[0])] if merges else ()
            return {label: " ".join(filter(None, (figures, text))) for label, figures, text in stats.lines(stats.summary(c, merged, tickets, others, 0, (), ()))}
        all_hours = "All hours over the delivered tickets"
        got = said([600, 1200, 1800, 3600, 10800])
        self.assertEqual(got["Per ticket"], "Half took more than 30 min and $5.00 at list price (the median). Average 1 h and $10.00. "
                                            "From 10 min to 3 h, and $1.67 to $30.00. Over 5 of 5 tickets.")
        self.assertEqual(got["Not in those figures"], "3 h, 38% of this month's active time, and $30.00 at list price: 2 h on tickets without a merge that is known "
                                                      "to be theirs this month, 1 h without a ticket. A price from the figures per ticket alone is too low.")
        self.assertEqual(got[all_hours], "$16.00 and 1 h 36 min a ticket. An upper limit: this month's work that is not finished is in it.")
        # with hours that are not certain: at least
        self.assertEqual(said([600, 1200, 1800, 3600, 10800], unsure=2)["Per ticket"],
                         "Half took at least 30 min and $5.00 at list price (the median). Average at least 1 h and $10.00. From 10 min to 3 h, and "
                         "$1.67 to $30.00. Over 5 of 5 tickets. 2 of 5 tickets have hours that are not certain and not counted.")
        # the hours of earlier months are in all hours: never under the average
        got = said([3600, 7200], outside=(0, 0), earlier=3000)
        self.assertEqual(got["Per ticket"], "2 tickets: average 1 h 30 min and $15.00 at list price. Too few for a usual price. With their hours of earlier months.")
        self.assertEqual(got[all_hours], "$15.00 and 1 h 30 min a ticket. An upper limit: this month's work that is not finished is in it, and the earlier hours of these tickets.")
        self.assertIn("; earlier hours that are not certain are not.", said([3600, 7200], earlier=3000, unsure=1, doubt="2026-02-27")[all_hours])
        self.assertEqual(said([36000], outside=(0, 0), left=[(0, "no hours")])[all_hours],
                         "not given: it would come out under the average, as 1 of 2 tickets has no or few recorded hours.")
        self.assertNotIn("Not in those figures", said([3600], outside=(0, 0)))
        # most of the recorded tickets are not in it: no median; those without hours do not count for that
        few = [(7200, "not built")] * 6
        self.assertEqual(said([3600] * 5, left=few)["Per ticket"], "Known for only 5 of 11 tickets: average 1 h and $10.00 at list price. "
                                                                   "Not a usual price: the 6 left out took 2 h and $20.00 on average.")
        self.assertTrue(said([3600] * 5, left=[(60, "not built")] * 6)["Per ticket"].endswith("at list price. Not a usual price."))
        self.assertIn("(the median)", said([3600] * 5, left=[*few[:5], (0, "no hours")])["Per ticket"])
        # too few merges that are tied
        got = said([3600] * 5, merges=(39, 5))
        self.assertEqual(got[all_hours], "not given: only 5 of 39 merge requests could be tied to a ticket.")
        self.assertFalse({"Per ticket", "Not in those figures", "Left out of the figures per ticket"} & got.keys())
        self.assertTrue(said([3600] * 5, merges=(9, 5))[all_hours].endswith(
            "is in it. 4 merge requests without a certain ticket are not counted as tickets, so it can be lower."))
        self.assertEqual(said([3600] * 5, merges=(7, 7))["Delivered"], "7 merge requests merged, 5 tickets. 2 tickets count in the month of their last merge.")
        self.assertEqual(said([], outside=(0, 0), merges=(21, 0)), {"Delivered": "21 merge requests merged. None could be tied to a ticket for certain."})


class ShownTest(Case):
    def test_the_command_line_and_the_page(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.count(then=stats.count)
        state = server.State(self.root, data_dir=self.tmp / "data", state_dir=self.tmp / "state")
        state.hours_dir = self.store
        web = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(state, server.Tailnet(False)))
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)

        def get(path, token=state.token):
            request = urllib.request.Request(f"http://127.0.0.1:{web.server_address[1]}{path}", headers={"X-Office-Token": token})
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.read().decode()
        with mock.patch.object(hours, "count", side_effect=AssertionError("a request counted")):
            self.assertEqual(json.loads(get("/api/hours?month=2026-03"))["customers"][0]["customer"], "acme")
            self.assertEqual(len(get("/api/hours.csv?month=2026-03&customer=acme").splitlines()), 3)
            self.assertEqual(len(get("/api/hours.csv?month=2026-03&customer=").splitlines()), 1)
            with self.assertRaises(urllib.error.HTTPError) as refused:
                get("/api/hours", token="wrong")
            refused.exception.close()
            self.assertEqual(get("/api/tickets.csv?month=2026-03").split(",")[:2], ["customer", "ticket"])
            for wrong in ("/api/hours?month=2026-13", "/api/hours.csv?month=2026-00", "/api/tickets.csv?month=x"):
                with self.assertRaises(urllib.error.HTTPError) as unknown:
                    get(wrong)
                self.assertEqual((unknown.exception.code, json.loads(unknown.exception.read())["error"]),
                                 (400, "There is no such month. A month is written as 2027-01."))
                unknown.exception.close()
            state.hours_dir = self.tmp / "none"                        # nothing counted yet: no CSV
            self.assertTrue(json.loads(get("/api/hours?month=2026-03"))["first"])
            with self.assertRaises(urllib.error.HTTPError) as early:
                get("/api/hours.csv?month=2026-03")
            self.assertEqual(early.exception.code, 409)
            early.exception.close()
            state.hours_dir = self.store
        with mock.patch.object(server.subprocess, "Popen") as job:
            job.return_value.poll.return_value = None
            for at in (DAY, DAY + 10, DAY + 7200):                   # at the start, and not again while one runs
                state.hours_tick(at)
            job.return_value.poll.return_value = 0
            state.hours_tick(DAY + 7200)
        self.assertEqual(job.call_count, 2)
        self.assertEqual(job.call_args.args[0][2:], ["hours", "--count", "--root", str(self.root)])
        said = io.StringIO()
        # git cannot read the made-up repo: the figures are there, and the command fails with its name
        with self.assertRaises(SystemExit) as failed, mock.patch.object(server, "count_hours", return_value={}), mock.patch.object(server, "HOURS_DIR", self.store), \
                mock.patch.object(sys, "argv", ["server.py", "hours", "Acme", "--month", "2026-03"]), \
                mock.patch.object(server, "load_config"), mock.patch.object(pm_config, "customers", return_value=self.configs), \
                contextlib.redirect_stdout(said):
            server.main()
        self.assertEqual(failed.exception.code, "Merges can be missing. Could not be read at the last count: shop.")
        self.assertRegex(said.getvalue(), r"Acme +1 min +no price for claude-x +1 min +1\n")
        self.assertIn("Only 10 to 11 March 2026 is recorded.", said.getvalue())
        self.assertRegex(said.getvalue(), r"Your own time \(estimate\): Under 5 min, from when you typed")
        self.assertRegex(said.getvalue(), r"List price: .*list prices of \d{4}-\d\d-\d\d, not what the subscription costs")
        # the cost tracker of the hooks sums main sessions only; what the status line writes is all of a session
        tracker, line = self.tmp / "metrics" / "costs.jsonl", self.tmp / "agent-office-cost.jsonl"
        tracker.parent.mkdir()
        line.write_text("")
        self.assertFalse(server.main_sessions_only([tracker, line]))
        tracker.write_text("")
        self.assertTrue(server.main_sessions_only([tracker, line]))
        self.assertIn("no ticket", said.getvalue())
        wrong = io.StringIO()
        with mock.patch.object(server, "count_hours", side_effect=AssertionError("counted")), \
                mock.patch.object(sys, "argv", ["server.py", "hours", "--month", "2026-13"]), \
                contextlib.redirect_stderr(wrong), self.assertRaises(SystemExit) as stopped:
            server.main()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("a month as 2027-01", wrong.getvalue())


if __name__ == "__main__":
    unittest.main()
