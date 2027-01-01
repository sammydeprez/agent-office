"""How long the agents themselves worked, per customer. Made-up logs in a temporary folder only."""
import calendar
import contextlib
import csv
import io
import json
import os
import shutil
import sqlite3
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

    def count(self):
        return hours.count(self.store, self.root, self.configs, server.customer_of, claude=self.claude, codex=self.codex,
                           questions=self.questions, now=DAY + 86400)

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
            self.assertIn("1 day is counted by an earlier rule (definition 2)", server.hours_text(got, {}))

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
                         ("30.0", "2026-03-10", "2026-03-11", "1"))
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
            self.assertEqual(command("--csv")[1:], ("", 0))


class ShownTest(Case):
    def test_the_command_line_and_the_page(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.count()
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
            for wrong in ("/api/hours?month=2026-13", "/api/hours.csv?month=2026-00"):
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
        with mock.patch.object(server, "count_hours", return_value={}), mock.patch.object(server, "HOURS_DIR", self.store), \
                mock.patch.object(sys, "argv", ["server.py", "hours", "Acme", "--month", "2026-03"]), \
                mock.patch.object(server, "load_config"), mock.patch.object(pm_config, "customers", return_value=self.configs), \
                contextlib.redirect_stdout(said):
            server.main()
        self.assertRegex(said.getvalue(), r"Acme +1 min +no price for claude-x +1 min +1\n")
        self.assertIn("Only 10 to 11 March 2026 is recorded.", said.getvalue())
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
