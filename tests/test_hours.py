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

    def test_a_prompt_that_the_office_saw_and_he_answered_is_not_active(self):
        self.write("a", Log(self.shop).msg(0).run(0, seconds=600))
        self.questions.write_text(json.dumps({"kind": "blocked", "status": "answered", "cwd": str(self.shop),
                                              "askedAt": DAY + 12, "answeredAt": DAY + 512}) + "\n")
        self.count()
        self.assertEqual(self.active(), 110)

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
        self.assertEqual(self.active(), 30)
        self.count()
        self.assertEqual((self.active(), round(self.report()["clock"]), self.report()["agents"][0]["runs"]), (90, 90, 3))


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
        brief = f"Build it, brief {self.shop}/.agent-work/tickets/SHOP-7/brief.md"
        self.write("s/subagents/agent-1", Log(self.shop, True).msg(0, brief, who="coordinator").run(0), {"agentType": "builder"})
        self.write("s/subagents/agent-2", Log(self.shop, True).msg(0, "no path", who="coordinator").run(0),
                   {"agentType": "builder", "description": "SHOP-142 and SHOP-9999"})
        self.write("c", Log(self.shop).msg(50, brief).run(50))                       # what you say to your own session names no ticket
        self.count()
        self.assertEqual(sorted(t["ticket"] for t in self.report()["tickets"]), ["", "SHOP-142", "SHOP-7"])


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
            + line(506, "event_msg", type="task_complete") + line(900, "response_item", type="reasoning", id="r2")
        self.codex.mkdir()
        (self.codex / "rollout.jsonl").write_text(text)
        self.count()
        agent = self.report()["agents"][0]
        self.assertEqual((agent["tool"], agent["role"], round(agent["active"]), agent["input"], agent["cacheRead"], agent["output"]),
                         ("Codex", "codex", 10 + 20 + 1 + 5, 40, 60, 7))
        self.assertAlmostEqual(agent["cost"], (40 * 2 + 60 * 0.10 + 7 * 10) / 1e6)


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
        with mock.patch.object(hours, "DEFINITION", hours.DEFINITION + 1):
            self.count()
            self.assertEqual(self.active(), 30)
            path.unlink()
        self.assertEqual(self.active(), 30)

    def test_csv(self):
        self.write("a", Log(self.shop).msg(0).run(0))
        self.count()
        lines = hours.csv_text(self.store, "2026-03").splitlines()
        self.assertTrue(lines[0].startswith("day,customer,repo,ticket,tool,role,model,active_seconds"))
        self.assertEqual(len(lines), 3)                                # one row of work, one of the day
        self.assertIn("no price for claude-x", lines[1])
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
        self.assertIn(",no price for claude-x,", text)
        priced = [float(r["cost_usd"]) for r in csv.DictReader(io.StringIO(text)) if r["cost_usd"][:1].isdigit()]
        self.assertAlmostEqual(sum(priced), row["cost"], places=3)
        self.assertRegex(hours.report(self.store, "2026-03")["costNote"], r"list prices of \d{4}-\d\d-\d\d.*not what the subscription costs")

    def test_a_customer_json_that_cannot_be_read_stops_the_count(self):
        base = self.tmp / "customers"
        good = {c["id"]: json.dumps({"name": c["name"], "folders": c["folders"]}) for c in self.configs}
        for cid, text in (("acme", good["acme"]), ("globex", "{")):
            (base / cid).mkdir(parents=True)
            (base / cid / "customer.json").write_text(text)
        self.write("a", Log(self.portal).msg(0).run(0))
        with mock.patch.object(pm_config, "BASE", base), mock.patch.object(server, "CLAUDE_PROJECTS", self.claude), \
                mock.patch.object(server, "CODEX_SESSIONS", self.codex), mock.patch.object(server, "QLOG", self.questions):
            def run():
                server.count_hours(self.root, self.store)
                got = hours.report(self.store, "2026-03")
                return got["stopped"], [c["customer"] for c in got["customers"]]
            self.assertEqual(run(), (["globex"], []))
            os.chmod(base, 0)                                          # not even the list of customers
            self.addCleanup(os.chmod, base, 0o700)
            self.assertEqual(run(), (["(the customers folder)"], []))
            os.chmod(base, 0o700)
            (base / "globex" / "customer.json").write_text(good["globex"])
            self.assertEqual(run(), ([], ["globex"]))                  # taken up in the next run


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
        self.assertRegex(said.getvalue(), r"Acme +0\.0 h +0\.0 h +1 +no price for claude-x")
        # the cost tracker of the hooks sums main sessions only; what the status line writes is all of a session
        tracker, line = self.tmp / "metrics" / "costs.jsonl", self.tmp / "agent-office-cost.jsonl"
        tracker.parent.mkdir()
        line.write_text("")
        self.assertFalse(server.main_sessions_only([tracker, line]))
        tracker.write_text("")
        self.assertTrue(server.main_sessions_only([tracker, line]))
        self.assertIn("no ticket", said.getvalue())


if __name__ == "__main__":
    unittest.main()
